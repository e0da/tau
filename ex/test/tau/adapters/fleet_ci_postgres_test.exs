defmodule Tau.Adapters.FleetCiPostgresTest do
  use ExUnit.Case, async: false

  alias Tau.Composition.FleetCi
  alias Tau.Test.PgCluster

  @sha String.duplicate("b", 40)
  @consumer "fleet_ci_admission"

  setup_all do
    cluster = PgCluster.start!()
    :ok = FleetCi.migrate!(cluster.conn)
    :ok = FleetCi.migrate!(cluster.conn)

    on_exit(fn -> PgCluster.stop!(cluster) end)

    {:ok, conn: cluster.conn, socket_dir: cluster.socket_dir}
  end

  setup %{conn: conn} do
    Postgrex.query!(
      conn,
      "TRUNCATE fleet_ci_generations, fleet_ci_admissions, fleet_ci_consumer_cursors",
      []
    )

    :ok
  end

  defp policy(revision \\ "pol-v1") do
    %{
      repos: %{
        "acme/private-app" => %{
          visibility: "private:acme",
          trust_boundary: "tb.acme",
          installation_id: 42_001,
          default_branch: "main",
          ci_app_id: 90_001,
          check_names: ["tau / ci"],
          policy_revision: revision
        }
      }
    }
  end

  defp push_event(overrides) do
    Map.merge(
      %{
        consumer_id: @consumer,
        journal_seq: 10,
        delivery_id: "deliv-push-1",
        trigger: :push,
        repo_id: "acme/private-app",
        commit_sha: @sha,
        installation_id: 42_001,
        ref: "refs/heads/main"
      },
      overrides
    )
  end

  defp pr_event(overrides) do
    Map.merge(
      %{
        consumer_id: @consumer,
        journal_seq: 11,
        delivery_id: "deliv-pr-1",
        trigger: :pull_request,
        repo_id: "acme/private-app",
        commit_sha: @sha,
        installation_id: 42_001,
        action: "opened",
        is_fork: false
      },
      overrides
    )
  end

  defp rerequest_event(overrides) do
    Map.merge(
      %{
        consumer_id: @consumer,
        journal_seq: 20,
        delivery_id: "deliv-rerun-1",
        trigger: :rerequest,
        repo_id: "acme/private-app",
        commit_sha: @sha,
        installation_id: 42_001,
        ci_app_id: 90_001
      },
      overrides
    )
  end

  test "admits generation 1 atomically with cursor and replays idempotently", %{conn: conn} do
    assert FleetCi.cursor(conn, @consumer) == 0

    assert {:ok, :admitted, result} = FleetCi.admit(conn, policy(), push_event(%{}))
    assert result.generations == [%{check_name: "tau / ci", generation: 1, status: :created}]
    assert FleetCi.cursor(conn, @consumer) == 10

    assert [gen1] = FleetCi.generations(conn, "acme/private-app", @sha, "tau / ci")
    assert gen1.generation == 1
    assert gen1.policy_revision == "pol-v1"
    assert gen1.verdict == "none"
    assert gen1.external_id == "acme/private-app:#{@sha}:tau / ci:gen:1"

    assert {:ok, :duplicate, dup} = FleetCi.admit(conn, policy("pol-v2"), push_event(%{}))
    assert dup.delivery_id == "deliv-push-1"
    assert FleetCi.cursor(conn, @consumer) == 10
    assert length(FleetCi.generations(conn, "acme/private-app", @sha, "tau / ci")) == 1
  end

  test "concurrent push and PR deliveries upsert a single generation 1", %{
    conn: conn,
    socket_dir: socket_dir
  } do
    conn2 =
      start_supervised!(
        {Postgrex, socket_dir: socket_dir, username: "tau_app", database: "tau_test"}
      )

    t1 = Task.async(fn -> FleetCi.admit(conn, policy(), push_event(%{journal_seq: 20})) end)
    t2 = Task.async(fn -> FleetCi.admit(conn2, policy(), pr_event(%{journal_seq: 21})) end)
    results = [Task.await(t1), Task.await(t2)]

    assert Enum.all?(results, &match?({:ok, :admitted, _}, &1))

    statuses =
      results |> Enum.map(fn {:ok, :admitted, r} -> hd(r.generations).status end) |> Enum.sort()

    assert statuses == [:created, :existing]

    assert [%{generation: 1, policy_revision: "pol-v1"}] =
             FleetCi.generations(conn, "acme/private-app", @sha, "tau / ci")

    assert FleetCi.cursor(conn, @consumer) == 21
  end

  test "rerequest creates g+1 once per delivery_id, freezes policy_revision, and retains prior generations",
       %{conn: conn, socket_dir: socket_dir} do
    assert {:error, {:rejected, :unknown_check_suite}} =
             FleetCi.admit(
               conn,
               policy(),
               rerequest_event(%{delivery_id: "deliv-rerun-unknown", journal_seq: 5})
             )

    assert FleetCi.cursor(conn, @consumer) == 5
    assert FleetCi.generations(conn, "acme/private-app", @sha, "tau / ci") == []

    assert {:ok, :admitted, _} =
             FleetCi.admit(conn, policy("pol-v1"), push_event(%{journal_seq: 10}))

    assert {:ok, :admitted, rerun1} =
             FleetCi.admit(conn, policy("pol-v2"), rerequest_event(%{journal_seq: 20}))

    assert rerun1.generations == [%{check_name: "tau / ci", generation: 2, status: :created}]

    assert {:ok, :duplicate, _} =
             FleetCi.admit(conn, policy("pol-v3"), rerequest_event(%{journal_seq: 20}))

    conn2 =
      start_supervised!(
        {Postgrex, socket_dir: socket_dir, username: "tau_app", database: "tau_test"}
      )

    t1 =
      Task.async(fn ->
        FleetCi.admit(
          conn,
          policy("pol-v3"),
          rerequest_event(%{delivery_id: "deliv-rerun-2", journal_seq: 21})
        )
      end)

    t2 =
      Task.async(fn ->
        FleetCi.admit(
          conn2,
          policy("pol-v4"),
          rerequest_event(%{delivery_id: "deliv-rerun-3", journal_seq: 22})
        )
      end)

    assert [{:ok, :admitted, _}, {:ok, :admitted, _}] = [Task.await(t1), Task.await(t2)]

    gens = FleetCi.generations(conn, "acme/private-app", @sha, "tau / ci")
    assert Enum.map(gens, & &1.generation) == [1, 2, 3, 4]
    assert Enum.at(gens, 0).policy_revision == "pol-v1"
    assert Enum.at(gens, 1).policy_revision == "pol-v2"
    assert FleetCi.cursor(conn, @consumer) == 22
  end

  test "rejects fork heads and unauthorized repos loudly while advancing cursor atomically", %{
    conn: conn
  } do
    fork_event = pr_event(%{delivery_id: "deliv-fork-1", journal_seq: 30, is_fork: true})

    assert {:error, {:rejected, :fork_head_rejected}} =
             FleetCi.admit(conn, policy(), fork_event)

    assert FleetCi.cursor(conn, @consumer) == 30
    assert FleetCi.generations(conn, "acme/private-app", @sha, "tau / ci") == []

    assert {:ok, %{decision: "rejected", reason: "fork_head_rejected"}} =
             FleetCi.admission(conn, "deliv-fork-1")

    assert {:error, {:rejected, :fork_head_rejected}} =
             FleetCi.admit(conn, policy(), fork_event)

    assert {:error, {:rejected, :repo_not_opted_in}} =
             FleetCi.admit(
               conn,
               policy(),
               push_event(%{delivery_id: "deliv-unopted", repo_id: "acme/other", journal_seq: 31})
             )

    assert FleetCi.cursor(conn, @consumer) == 31
  end

  test "crash before commit rolls back generations, admission, and cursor together", %{conn: conn} do
    Postgrex.query!(
      conn,
      """
      CREATE OR REPLACE FUNCTION fail_cursor_update() RETURNS trigger AS $$
      BEGIN
        RAISE EXCEPTION 'simulated crash before cursor commit';
      END;
      $$ LANGUAGE plpgsql
      """,
      []
    )

    Postgrex.query!(
      conn,
      """
      CREATE TRIGGER crash_before_cursor_commit
      BEFORE INSERT OR UPDATE ON fleet_ci_consumer_cursors
      FOR EACH ROW EXECUTE FUNCTION fail_cursor_update()
      """,
      []
    )

    assert_raise Postgrex.Error, ~r/simulated crash before cursor commit/, fn ->
      FleetCi.admit(conn, policy(), push_event(%{delivery_id: "deliv-crash-1", journal_seq: 40}))
    end

    assert FleetCi.cursor(conn, @consumer) == 0
    assert FleetCi.generations(conn, "acme/private-app", @sha, "tau / ci") == []
    assert :error == FleetCi.admission(conn, "deliv-crash-1")

    Postgrex.query!(
      conn,
      "DROP TRIGGER crash_before_cursor_commit ON fleet_ci_consumer_cursors",
      []
    )

    Postgrex.query!(conn, "DROP FUNCTION fail_cursor_update()", [])

    assert {:ok, :admitted, _} =
             FleetCi.admit(
               conn,
               policy(),
               push_event(%{delivery_id: "deliv-crash-1", journal_seq: 40})
             )

    assert FleetCi.cursor(conn, @consumer) == 40
    assert [%{generation: 1}] = FleetCi.generations(conn, "acme/private-app", @sha, "tau / ci")
  end
end
