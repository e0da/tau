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
      "TRUNCATE fleet_ci_publish_intents, fleet_ci_generations, fleet_ci_admissions, fleet_ci_consumer_cursors, fleet_ci_workers",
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

  defp admit_gen1!(conn, extra_repo_policy \\ %{}) do
    pol =
      update_in(policy(), [:repos, "acme/private-app"], &Map.merge(&1, extra_repo_policy))

    {:ok, :admitted, _} = FleetCi.admit(conn, pol, push_event(%{}))
    [gen1] = FleetCi.generations(conn, "acme/private-app", @sha, "tau / ci")
    gen1
  end

  defp register_tier!(conn, worker_id, tier, now, overrides \\ %{}) do
    params =
      Map.merge(
        %{
          worker_id: worker_id,
          trust_boundary: "tb.acme",
          capabilities: ["linux"],
          priority_tier: tier,
          now: now
        },
        overrides
      )

    {:ok, worker} = FleetCi.register_worker(conn, params)
    worker
  end

  defp claim_opts(worker_id, now, overrides \\ %{}) do
    Map.merge(
      %{
        worker_id: worker_id,
        lease_ttl_seconds: 30,
        heartbeat_ttl_seconds: 20,
        grace_seconds: 15,
        now: now
      },
      overrides
    )
  end

  defp with_blocked_request(conn, socket_dir, lock_sql, operation, after_blocked) do
    blocker =
      start_supervised!(
        {Postgrex, socket_dir: socket_dir, username: "tau_app", database: "tau_test"}
      )

    %{rows: [[request_pid]]} = Postgrex.query!(conn, "SELECT pg_backend_pid()", [])

    assert {:ok, {task, marker}} =
             Postgrex.transaction(blocker, fn tx ->
               Postgrex.query!(tx, lock_sql, [])
               task = Task.async(operation)
               await_lock_wait!(tx, request_pid, System.monotonic_time(:millisecond) + 2_000)
               {task, after_blocked.(tx)}
             end)

    {Task.await(task), marker}
  end

  defp await_lock_wait!(tx, request_pid, deadline) do
    case Postgrex.query!(tx, "SELECT cardinality(pg_blocking_pids($1))", [request_pid]).rows do
      [[0]] ->
        assert System.monotonic_time(:millisecond) < deadline, "request never waited for row lock"
        await_lock_wait!(tx, request_pid, deadline)

      [[_]] ->
        :ok
    end
  end

  for operation <- [:renew_lease, :submit_verdict] do
    test "#{operation} rejects a lease expired at the row lock fence", %{
      conn: conn,
      socket_dir: socket_dir
    } do
      admit_gen1!(conn)
      register_tier!(conn, "w-fence", 1, nil)
      assert {:ok, :claimed, lease} = FleetCi.claim_lease(conn, claim_opts("w-fence", nil))

      params =
        case unquote(operation) do
          :renew_lease ->
            lease
            |> Map.take([:repo_id, :commit_sha, :check_name, :generation, :lease_epoch])
            |> Map.merge(%{worker_id: "w-fence", lease_ttl_seconds: 30})

          :submit_verdict ->
            verdict_opts("w-fence", lease, "success", nil)
        end

      {result, _} =
        with_blocked_request(
          conn,
          socket_dir,
          "SELECT 1 FROM fleet_ci_generations WHERE generation = 1 FOR UPDATE",
          fn -> apply(FleetCi, unquote(operation), [conn, params]) end,
          fn tx ->
            Postgrex.query!(
              tx,
              "UPDATE fleet_ci_generations SET lease_expires_at = clock_timestamp() WHERE generation = 1",
              []
            )
          end
        )

      assert {:error, :lease_expired} = result
      assert {:ok, []} = FleetCi.list_pending_publish_intents(conn)
    end
  end

  test "default clock starts a claimed lease after waiting for the worker row", %{
    conn: conn,
    socket_dir: socket_dir
  } do
    admit_gen1!(conn)
    register_tier!(conn, "w-fence", 1, nil)

    {{:ok, :claimed, lease}, %{rows: [[before_unlock]]}} =
      with_blocked_request(
        conn,
        socket_dir,
        "SELECT 1 FROM fleet_ci_workers WHERE worker_id = 'w-fence' FOR UPDATE",
        fn -> FleetCi.claim_lease(conn, claim_opts("w-fence", nil)) end,
        fn tx -> Postgrex.query!(tx, "SELECT clock_timestamp()", []) end
      )

    assert DateTime.compare(lease.lease_expires_at, DateTime.add(before_unlock, 30, :second)) !=
             :lt
  end

  test "worker registry fails closed on unknown workers, invalid tiers, and empty capabilities",
       %{
         conn: conn
       } do
    assert {:error, :invalid_worker} =
             FleetCi.register_worker(conn, %{
               worker_id: "w-bad",
               trust_boundary: "tb.acme",
               capabilities: ["linux"],
               priority_tier: 0
             })

    assert {:error, :invalid_worker} =
             FleetCi.register_worker(conn, %{
               worker_id: "w-bad",
               trust_boundary: "tb.acme",
               capabilities: [],
               priority_tier: 1
             })

    assert {:error, :unknown_worker} =
             FleetCi.heartbeat_worker(conn, %{worker_id: "w-missing"})

    assert {:error, :unknown_worker} =
             FleetCi.pause_worker(conn, %{worker_id: "w-missing"})

    assert {:error, :unknown_worker} =
             FleetCi.resume_worker(conn, %{worker_id: "w-missing"})

    assert {:error, :unknown_worker} =
             FleetCi.claim_lease(conn, claim_opts("w-missing", nil))
  end

  test "tier 1 claims immediately while tier 2 is blocked during grace window and claims after grace",
       %{conn: conn} do
    gen1 = admit_gen1!(conn)
    t0 = gen1.queued_at
    register_tier!(conn, "w-tier1", 1, t0)
    register_tier!(conn, "w-tier2", 2, t0)

    t5 = DateTime.add(t0, 5, :second)

    assert {:ok, :none_available, next_at} =
             FleetCi.claim_lease(conn, claim_opts("w-tier2", t5))

    assert next_at == DateTime.add(t0, 15, :second)

    t15 = DateTime.add(t0, 15, :second)
    assert {:ok, :claimed, lease} = FleetCi.claim_lease(conn, claim_opts("w-tier2", t15))
    assert lease.lease_owner == "w-tier2"
    assert lease.lease_epoch == 1
    assert lease.queued_at == t0
  end

  test "pausing tier 1 transitions active->draining when leased and active->paused when idle, unlocking immediate tier 2 fallback",
       %{conn: conn} do
    gen1 = admit_gen1!(conn)
    t0 = gen1.queued_at
    register_tier!(conn, "w-tier1", 1, t0)
    register_tier!(conn, "w-tier2", 2, t0)

    assert {:ok, %{availability: "paused"}} =
             FleetCi.pause_worker(conn, %{worker_id: "w-tier1", now: t0})

    t2 = DateTime.add(t0, 2, :second)
    assert {:ok, :claimed, t2_lease} = FleetCi.claim_lease(conn, claim_opts("w-tier2", t2))
    assert t2_lease.lease_owner == "w-tier2"

    assert {:ok, %{availability: "active"}} =
             FleetCi.resume_worker(conn, %{worker_id: "w-tier1", now: t2})

    assert {:ok, %{availability: "draining"}} =
             FleetCi.pause_worker(conn, %{worker_id: "w-tier2", now: t2})

    assert {:error, :worker_not_active} =
             FleetCi.claim_lease(conn, claim_opts("w-tier2", t2))

    # Pausing did not cancel tier 2's live lease; tier 2 can still renew while draining
    assert {:ok, renewed} =
             FleetCi.renew_lease(conn, %{
               worker_id: "w-tier2",
               repo_id: "acme/private-app",
               commit_sha: @sha,
               check_name: "tau / ci",
               generation: 1,
               lease_epoch: t2_lease.lease_epoch,
               lease_ttl_seconds: 30,
               now: DateTime.add(t2, 5, :second)
             })

    assert renewed.lease_expires_at == DateTime.add(t2, 35, :second)
  end

  test "stale tier 1 heartbeat unlocks immediate tier 2 fallback", %{conn: conn} do
    gen1 = admit_gen1!(conn)
    t0 = gen1.queued_at
    register_tier!(conn, "w-tier1", 1, t0)
    register_tier!(conn, "w-tier2", 2, t0)

    t10 = DateTime.add(t0, 10, :second)
    {:ok, _} = FleetCi.heartbeat_worker(conn, %{worker_id: "w-tier2", now: t10})

    assert {:ok, :none_available, next_at} =
             FleetCi.claim_lease(conn, claim_opts("w-tier2", t10, %{grace_seconds: 60}))

    assert next_at == DateTime.add(t0, 20, :second)

    t20 = DateTime.add(t0, 20, :second)

    assert {:error, :worker_heartbeat_stale} =
             FleetCi.claim_lease(conn, claim_opts("w-tier1", t20))

    assert {:ok, :claimed, lease} =
             FleetCi.claim_lease(conn, claim_opts("w-tier2", t20, %{grace_seconds: 60}))

    assert lease.lease_owner == "w-tier2"
    assert lease.lease_epoch == 1
  end

  test "lease expiry and reclaim increment lease_epoch, preserve queued_at, drain former owner, and fence stale renewals",
       %{conn: conn} do
    gen1 = admit_gen1!(conn)
    t0 = gen1.queued_at
    register_tier!(conn, "w-tier1", 1, t0)
    register_tier!(conn, "w-tier2", 2, t0)

    assert {:ok, :claimed, lease1} = FleetCi.claim_lease(conn, claim_opts("w-tier1", t0))
    assert lease1.lease_epoch == 1

    assert {:error, :not_lease_owner} =
             FleetCi.renew_lease(conn, %{
               worker_id: "w-tier2",
               repo_id: "acme/private-app",
               commit_sha: @sha,
               check_name: "tau / ci",
               generation: 1,
               lease_epoch: 1,
               lease_ttl_seconds: 30,
               now: DateTime.add(t0, 5, :second)
             })

    {:ok, %{availability: "draining"}} =
      FleetCi.pause_worker(conn, %{worker_id: "w-tier1", now: DateTime.add(t0, 5, :second)})

    t30 = DateTime.add(t0, 30, :second)
    {:ok, _} = FleetCi.heartbeat_worker(conn, %{worker_id: "w-tier2", now: t30})

    assert {:error, :lease_expired} =
             FleetCi.renew_lease(conn, %{
               worker_id: "w-tier1",
               repo_id: "acme/private-app",
               commit_sha: @sha,
               check_name: "tau / ci",
               generation: 1,
               lease_epoch: 1,
               lease_ttl_seconds: 30,
               now: t30
             })

    assert {:ok, :claimed, lease2} = FleetCi.claim_lease(conn, claim_opts("w-tier2", t30))
    assert lease2.lease_owner == "w-tier2"
    assert lease2.lease_epoch == 2
    assert lease2.queued_at == t0

    assert {:ok, %{availability: "paused"}} = FleetCi.worker(conn, "w-tier1")

    assert {:error, :stale_lease_epoch} =
             FleetCi.renew_lease(conn, %{
               worker_id: "w-tier1",
               repo_id: "acme/private-app",
               commit_sha: @sha,
               check_name: "tau / ci",
               generation: 1,
               lease_epoch: 1,
               lease_ttl_seconds: 30,
               now: DateTime.add(t30, 1, :second)
             })
  end

  test "expire_leases fences former owners and transitions draining workers to paused", %{
    conn: conn
  } do
    gen1 = admit_gen1!(conn)
    t0 = gen1.queued_at
    register_tier!(conn, "w-tier1", 1, t0)

    assert {:ok, :claimed, lease1} = FleetCi.claim_lease(conn, claim_opts("w-tier1", t0))
    assert lease1.lease_epoch == 1

    {:ok, %{availability: "draining"}} =
      FleetCi.pause_worker(conn, %{worker_id: "w-tier1", now: DateTime.add(t0, 5, :second)})

    t30 = DateTime.add(t0, 30, :second)

    assert {:ok, %{expired_count: 1, paused_workers: ["w-tier1"]}} =
             FleetCi.expire_leases(conn, %{now: t30})

    assert {:ok, %{availability: "paused"}} = FleetCi.worker(conn, "w-tier1")

    assert {:error, :lease_expired} =
             FleetCi.renew_lease(conn, %{
               worker_id: "w-tier1",
               repo_id: "acme/private-app",
               commit_sha: @sha,
               check_name: "tau / ci",
               generation: 1,
               lease_epoch: 1,
               lease_ttl_seconds: 30,
               now: t30
             })

    {:ok, _} = FleetCi.resume_worker(conn, %{worker_id: "w-tier1", now: t30})
    assert {:ok, :claimed, lease2} = FleetCi.claim_lease(conn, claim_opts("w-tier1", t30))
    assert lease2.lease_epoch == 2
    assert lease2.queued_at == t0
  end

  test "concurrent claim_lease grants a generation to at most one worker", %{
    conn: conn,
    socket_dir: socket_dir
  } do
    gen1 = admit_gen1!(conn)
    t0 = gen1.queued_at
    register_tier!(conn, "w-a", 1, t0)
    register_tier!(conn, "w-b", 1, t0)

    conn2 =
      start_supervised!(
        {Postgrex, socket_dir: socket_dir, username: "tau_app", database: "tau_test"}
      )

    t1 = Task.async(fn -> FleetCi.claim_lease(conn, claim_opts("w-a", t0)) end)
    t2 = Task.async(fn -> FleetCi.claim_lease(conn2, claim_opts("w-b", t0)) end)
    results = [Task.await(t1), Task.await(t2)]

    claimed = Enum.filter(results, &match?({:ok, :claimed, _}, &1))
    none = Enum.filter(results, &match?({:ok, :none_available, _}, &1))

    assert length(claimed) == 1
    assert length(none) == 1
  end

  test "refuses trust_boundary and capability mismatches and works with default server clock", %{
    conn: conn
  } do
    gen1 = admit_gen1!(conn, %{required_capabilities: ["linux", "nix"]})
    t0 = gen1.queued_at

    register_tier!(conn, "w-wrong-tb", 1, t0, %{
      trust_boundary: "tb.other",
      capabilities: ["linux", "nix"]
    })

    register_tier!(conn, "w-missing-cap", 1, t0, %{capabilities: ["linux"]})
    register_tier!(conn, "w-capable-t2", 2, nil, %{capabilities: ["linux", "nix"]})

    assert {:ok, :none_available, nil} = FleetCi.claim_lease(conn, claim_opts("w-wrong-tb", t0))

    assert {:ok, :none_available, nil} =
             FleetCi.claim_lease(conn, claim_opts("w-missing-cap", t0))

    # Tier 1 incapable worker does not block Tier 2 capable worker (using Postgres NOW())
    assert {:ok, :claimed, lease} =
             FleetCi.claim_lease(conn, claim_opts("w-capable-t2", nil))

    assert lease.lease_owner == "w-capable-t2"
    assert lease.lease_epoch == 1
  end

  test "superseded generations are never claimed and ignored by next_eligibility_at", %{
    conn: conn
  } do
    gen1 = admit_gen1!(conn)
    t0 = gen1.queued_at

    # Backdate gen 1 queued_at so its grace window is already elapsed
    t_old = DateTime.add(t0, -60, :second)

    Postgrex.query!(
      conn,
      "UPDATE fleet_ci_generations SET queued_at = $1 WHERE generation = 1",
      [t_old]
    )

    {:ok, :admitted, _} = FleetCi.admit(conn, policy("pol-v2"), rerequest_event(%{}))
    [_, gen2] = FleetCi.generations(conn, "acme/private-app", @sha, "tau / ci")
    t2 = gen2.queued_at

    register_tier!(conn, "w-tier1", 1, t2)
    register_tier!(conn, "w-tier2", 2, t2)

    # Tier 2 is blocked by gen 2's grace window (superseded gen 1's elapsed grace is ignored)
    assert {:ok, :none_available, next_at} =
             FleetCi.claim_lease(conn, claim_opts("w-tier2", DateTime.add(t2, 5, :second)))

    assert next_at == DateTime.add(t2, 15, :second)

    # Tier 1 claims gen 2 (never superseded gen 1)
    assert {:ok, :claimed, lease} = FleetCi.claim_lease(conn, claim_opts("w-tier1", t2))
    assert lease.generation == 2

    # Subsequent claim sees gen 2 is leased and never claims superseded gen 1
    assert {:ok, :none_available, next_after} =
             FleetCi.claim_lease(conn, claim_opts("w-tier1", DateTime.add(t2, 1, :second)))

    assert next_after == lease.lease_expires_at
  end

  test "concurrent claim_lease and pause_worker never leaves a paused worker holding a live lease",
       %{conn: conn, socket_dir: socket_dir} do
    conn2 =
      start_supervised!(
        {Postgrex, socket_dir: socket_dir, username: "tau_app", database: "tau_test"}
      )

    for i <- 1..10 do
      Postgrex.query!(
        conn,
        "TRUNCATE fleet_ci_publish_intents, fleet_ci_generations, fleet_ci_admissions, fleet_ci_consumer_cursors, fleet_ci_workers",
        []
      )

      gen1 = admit_gen1!(conn)
      t0 = gen1.queued_at
      register_tier!(conn, "w-race-#{i}", 1, t0)

      t_claim = Task.async(fn -> FleetCi.claim_lease(conn, claim_opts("w-race-#{i}", t0)) end)

      t_pause =
        Task.async(fn -> FleetCi.pause_worker(conn2, %{worker_id: "w-race-#{i}", now: t0}) end)

      claim_res = Task.await(t_claim)
      {:ok, _} = Task.await(t_pause)
      {:ok, w} = FleetCi.worker(conn, "w-race-#{i}")

      case claim_res do
        {:ok, :claimed, _} -> assert w.availability == "draining"
        {:error, :worker_not_active} -> assert w.availability == "paused"
      end
    end
  end

  test "rejects trust_boundary change on re-registration while worker holds an active lease", %{
    conn: conn
  } do
    gen1 = admit_gen1!(conn)
    t0 = gen1.queued_at
    register_tier!(conn, "w-pinned", 1, t0)
    assert {:ok, :claimed, _} = FleetCi.claim_lease(conn, claim_opts("w-pinned", t0))

    assert {:error, :worker_has_active_lease} =
             FleetCi.register_worker(conn, %{
               worker_id: "w-pinned",
               trust_boundary: "tb.other",
               capabilities: ["linux"],
               priority_tier: 1,
               now: DateTime.add(t0, 5, :second)
             })

    assert {:ok, %{trust_boundary: "tb.acme"}} = FleetCi.worker(conn, "w-pinned")
  end

  defp verdict_opts(worker_id, lease, outcome, now, overrides \\ %{}) do
    Map.merge(
      %{
        worker_id: worker_id,
        repo_id: lease.repo_id,
        commit_sha: lease.commit_sha,
        check_name: lease.check_name,
        generation: lease.generation,
        lease_epoch: lease.lease_epoch,
        outcome: outcome,
        summary: "verdict: #{outcome}",
        duration_ms: 450,
        now: now
      },
      overrides
    )
  end

  test "submit_verdict atomically commits verdict + pending publish intent, supersedes older pending intents, and finishes draining worker",
       %{conn: conn} do
    gen1 = admit_gen1!(conn)
    t0 = gen1.queued_at
    register_tier!(conn, "w-tier1", 1, t0)

    assert {:ok, :claimed, lease1} = FleetCi.claim_lease(conn, claim_opts("w-tier1", t0))

    assert {:ok, %{availability: "draining"}} =
             FleetCi.pause_worker(conn, %{worker_id: "w-tier1", now: DateTime.add(t0, 2, :second)})

    t5 = DateTime.add(t0, 5, :second)

    assert {:ok, :committed, intent1} =
             FleetCi.submit_verdict(conn, verdict_opts("w-tier1", lease1, "failure", t5))

    assert intent1.external_id == gen1.external_id
    assert intent1.verdict == "failure"
    assert intent1.status == "pending"
    assert intent1.duration_ms == 450
    assert intent1.policy_revision == "pol-v1"
    assert intent1.worker_id == "w-tier1"
    assert intent1.lease_epoch == lease1.lease_epoch
    assert intent1.github_check_run_id == nil
    assert intent1.attempt_count == 0

    assert {:ok, %{availability: "paused"}} = FleetCi.worker(conn, "w-tier1")

    assert [%{generation: 1, verdict: "failure", lease_owner: nil, lease_expires_at: nil}] =
             FleetCi.generations(conn, "acme/private-app", @sha, "tau / ci")

    # Duplicate verdict submission is rejected loudly
    assert {:error, :generation_decided} =
             FleetCi.submit_verdict(conn, verdict_opts("w-tier1", lease1, "success", t5))

    # Rerequest creates gen 2; committing gen 2 supersedes gen 1's still-pending publish intent
    {:ok, :admitted, _} = FleetCi.admit(conn, policy("pol-v2"), rerequest_event(%{}))

    {:ok, _} =
      FleetCi.resume_worker(conn, %{worker_id: "w-tier1", now: DateTime.add(t5, 1, :second)})

    t6 = DateTime.add(t5, 1, :second)
    assert {:ok, :claimed, lease2} = FleetCi.claim_lease(conn, claim_opts("w-tier1", t6))
    assert lease2.generation == 2

    t10 = DateTime.add(t6, 4, :second)

    assert {:ok, :committed, intent2} =
             FleetCi.submit_verdict(conn, verdict_opts("w-tier1", lease2, "success", t10))

    assert intent2.generation == 2
    assert intent2.verdict == "success"
    assert intent2.status == "pending"
    assert intent2.policy_revision == "pol-v2"

    # Only gen 2 remains pending; gen 1 was superseded
    assert {:ok, [only_pending]} = FleetCi.list_pending_publish_intents(conn)
    assert only_pending.external_id == intent2.external_id

    checks = %{
      create: fn _ -> flunk("superseded intent cannot create a Check Run") end,
      find: fn _ -> flunk("superseded intent cannot reconcile a Check Run") end
    }

    assert {:ok, %{status: "superseded"}} =
             FleetCi.project_check(conn, intent1.external_id, checks)

    assert {:error, :invalid_publish_transition} =
             FleetCi.mark_publish_succeeded(conn, %{
               external_id: intent1.external_id,
               github_check_run_id: 77_001,
               now: t10
             })
  end

  test "submit_verdict fences stale lease_epoch, expired lease, wrong worker_id, and superseded generation",
       %{conn: conn} do
    gen1 = admit_gen1!(conn)
    t0 = gen1.queued_at
    register_tier!(conn, "w-tier1", 1, t0)
    register_tier!(conn, "w-tier2", 2, t0)

    assert {:ok, :claimed, lease1} = FleetCi.claim_lease(conn, claim_opts("w-tier1", t0))

    # Wrong worker_id
    assert {:error, :not_lease_owner} =
             FleetCi.submit_verdict(
               conn,
               verdict_opts("w-tier2", lease1, "success", DateTime.add(t0, 5, :second))
             )

    # Expired lease
    t30 = DateTime.add(t0, 30, :second)

    assert {:error, :lease_expired} =
             FleetCi.submit_verdict(conn, verdict_opts("w-tier1", lease1, "success", t30))

    # Tier 2 reclaims with epoch 2; Tier 1's stale epoch 1 is fenced
    {:ok, _} = FleetCi.heartbeat_worker(conn, %{worker_id: "w-tier2", now: t30})
    assert {:ok, :claimed, lease2} = FleetCi.claim_lease(conn, claim_opts("w-tier2", t30))
    assert lease2.lease_epoch == 2

    assert {:error, :stale_lease_epoch} =
             FleetCi.submit_verdict(
               conn,
               verdict_opts("w-tier1", lease1, "success", DateTime.add(t30, 1, :second))
             )

    # Rerequest creates gen 2; gen 1's live lease is now a stale generation
    {:ok, :admitted, _} = FleetCi.admit(conn, policy("pol-v2"), rerequest_event(%{}))

    assert {:error, :stale_generation} =
             FleetCi.submit_verdict(
               conn,
               verdict_opts("w-tier2", lease2, "success", DateTime.add(t30, 2, :second))
             )

    assert {:ok, []} = FleetCi.list_pending_publish_intents(conn)
  end

  test "recoverable infra_failure requeues preserving queued_at until max_infra_retries commits terminal infra_error",
       %{conn: conn} do
    gen1 = admit_gen1!(conn)
    t0 = gen1.queued_at
    register_tier!(conn, "w-tier1", 1, t0)

    # Attempt 1 -> requeued (infra_retry_count = 1 < 3)
    assert {:ok, :claimed, l1} = FleetCi.claim_lease(conn, claim_opts("w-tier1", t0))
    assert l1.lease_epoch == 1
    t5 = DateTime.add(t0, 5, :second)

    assert {:ok, :requeued, r1} =
             FleetCi.submit_verdict(conn, verdict_opts("w-tier1", l1, "infra_failure", t5))

    assert r1.infra_retry_count == 1
    assert r1.max_infra_retries == 3
    assert r1.queued_at == t0
    assert {:ok, []} = FleetCi.list_pending_publish_intents(conn)

    # Attempt 2 -> requeued (infra_retry_count = 2 < 3), lease_epoch bumps to 2, generation stays 1
    assert {:ok, :claimed, l2} = FleetCi.claim_lease(conn, claim_opts("w-tier1", t5))
    assert l2.generation == 1
    assert l2.lease_epoch == 2
    assert l2.queued_at == t0
    t10 = DateTime.add(t0, 10, :second)

    assert {:ok, :requeued, r2} =
             FleetCi.submit_verdict(conn, verdict_opts("w-tier1", l2, "infra_failure", t10))

    assert r2.infra_retry_count == 2
    assert {:ok, []} = FleetCi.list_pending_publish_intents(conn)

    # Attempt 3 -> exhausted (infra_retry_count = 3 >= 3) -> terminal infra_error + pending outbox
    assert {:ok, :claimed, l3} = FleetCi.claim_lease(conn, claim_opts("w-tier1", t10))
    assert l3.lease_epoch == 3
    t15 = DateTime.add(t0, 15, :second)

    assert {:ok, :terminal_infra_error, intent} =
             FleetCi.submit_verdict(conn, verdict_opts("w-tier1", l3, "infra_failure", t15))

    assert intent.verdict == "infra_error"
    assert intent.status == "pending"
    assert intent.external_id == gen1.external_id

    assert [%{verdict: "infra_error", infra_retry_count: 3, max_infra_retries: 3}] =
             FleetCi.generations(conn, "acme/private-app", @sha, "tau / ci")

    assert {:ok, [pending]} = FleetCi.list_pending_publish_intents(conn)
    assert pending.external_id == gen1.external_id
    assert pending.verdict == "infra_error"
  end

  test "GitHub projection requires the intent's admitted policy before minting", %{conn: conn} do
    intent = commit_first_publish_intent!(conn)
    broker = fn _, _ -> flunk("unauthorized projection cannot mint a CI App token") end

    for invalid <- [%{}, %{repos: []}, policy("pol-other")] do
      assert {:error, :unauthorized_ci_projection} =
               FleetCi.project_github_check(conn, intent.external_id, invalid, broker)
    end

    deny_mint = fn "acme/private-app", 90_001 -> {:error, :ci_app_mismatch} end

    assert {:error, :ci_app_mismatch} =
             FleetCi.project_github_check(conn, intent.external_id, policy(), deny_mint)

    id = intent.external_id

    assert {:ok, %{next_after: ^id, results: [{^id, {:error, :unauthorized_ci_projection}}]}} =
             FleetCi.project_github_page(conn, %{}, policy("pol-other"), broker)

    assert {:ok, [%{status: "pending"}]} = FleetCi.list_pending_publish_intents(conn)
  end

  test "publication pages advance past an unresolved create, which a fresh sweep can reconcile",
       %{conn: conn} do
    %{external_id: first_id} = commit_first_publish_intent!(conn)

    assert {:ok, %{status: "uncertain"}} =
             FleetCi.claim_publish_intent(conn, %{external_id: first_id})

    sha = String.duplicate("c", 40)

    assert {:ok, :admitted, _} =
             FleetCi.admit(conn, policy(), push_event(%{commit_sha: sha, delivery_id: "another"}))

    [generation] = FleetCi.generations(conn, "acme/private-app", sha, "tau / ci")
    now = DateTime.add(generation.queued_at, 10, :second)
    register_tier!(conn, "another-worker", 1, now)
    assert {:ok, :claimed, lease} = FleetCi.claim_lease(conn, claim_opts("another-worker", now))

    assert {:ok, :committed, %{external_id: second_id}} =
             FleetCi.submit_verdict(conn, verdict_opts("another-worker", lease, "failure", now))

    checks = %{
      create: fn %{external_id: ^second_id, verdict: "failure"} -> {:ok, 123} end,
      find: fn %{external_id: ^first_id} -> :not_found end
    }

    project = fn id -> FleetCi.project_check(conn, id, checks) end

    assert {:ok,
            %{next_after: ^first_id, results: [{^first_id, {:error, :check_run_unconfirmed}}]}} =
             FleetCi.project_page(conn, %{limit: 1}, project)

    assert {:ok, %{next_after: ^second_id, results: [{^second_id, {:ok, published}}]}} =
             FleetCi.project_page(conn, %{limit: 1, after: first_id}, project)

    assert %{status: "published", github_check_run_id: 123} = published

    assert {:ok, %{next_after: nil, results: []}} =
             FleetCi.project_page(conn, %{limit: 1, after: second_id}, project)

    assert {:ok, [%{external_id: ^first_id, status: "uncertain", attempt_count: 1}]} =
             FleetCi.list_pending_publish_intents(conn)

    recovered = %{checks | find: fn %{external_id: ^first_id} -> {:ok, 42} end}

    assert {:ok, %{next_after: ^first_id, results: [{^first_id, {:ok, confirmed}}]}} =
             FleetCi.project_page(conn, %{limit: 2}, &FleetCi.project_check(conn, &1, recovered))

    assert %{status: "published", github_check_run_id: 42} = confirmed
    assert {:ok, []} = FleetCi.list_pending_publish_intents(conn)
  end

  test "publication pages reject invalid or foreign cursors and unbounded limits", %{conn: conn} do
    %{external_id: id} = commit_first_publish_intent!(conn)
    project = fn _ -> flunk("invalid page requests cannot project a verdict") end

    assert {:error, :invalid_publish_cursor} =
             FleetCi.project_page(conn, %{after: "missing"}, project)

    assert {:error, :invalid_publish_cursor} =
             FleetCi.project_page(conn, %{repo_id: "other/private-app", after: id}, project)

    for invalid <- [%{limit: 1_001}, %{limit: 9_223_372_036_854_775_808}, %{after: <<0>>}] do
      assert {:error, :invalid_params} = FleetCi.project_page(conn, invalid, project)
    end

    assert {:ok, [%{external_id: ^id, status: "pending"}]} =
             FleetCi.list_pending_publish_intents(conn)
  end

  test "the broker reconciles an uncertain Check Run without recreating it", %{conn: conn} do
    intent = commit_first_publish_intent!(conn)
    external_id = intent.external_id
    owner = self()

    publisher = %{
      create: fn check ->
        send(owner, {:create, check})
        {:error, :connection_lost}
      end,
      find: fn check ->
        send(owner, {:find, check})
        :not_found
      end
    }

    assert {:error, :connection_lost} = FleetCi.project_check(conn, external_id, publisher)

    assert_received {:create,
                     %{
                       external_id: ^external_id,
                       repo_id: "acme/private-app",
                       commit_sha: @sha,
                       check_name: "tau / ci",
                       verdict: "success"
                     }}

    assert {:ok, [uncertain]} = FleetCi.list_pending_publish_intents(conn)
    assert uncertain.status == "uncertain"

    assert {:error, :invalid_params} =
             FleetCi.project_check(conn, %{uncertain | repo_id: "other/private-app"}, publisher)

    refute_received {:find, _}

    assert {:error, :check_run_unconfirmed} = FleetCi.project_check(conn, external_id, publisher)

    assert_received {:find,
                     %{
                       external_id: ^external_id,
                       repo_id: "acme/private-app",
                       commit_sha: @sha,
                       check_name: "tau / ci",
                       verdict: "success"
                     }}

    refute_received {:create, _}

    assert {:ok, [%{external_id: ^external_id, status: "uncertain"}]} =
             FleetCi.list_pending_publish_intents(conn)

    observed = %{publisher | find: fn %{external_id: ^external_id} -> {:ok, 81_000} end}

    assert {:ok, %{status: "published", github_check_run_id: 81_000}} =
             FleetCi.project_check(conn, external_id, observed)

    refute_received {:create, _}
  end

  test "an out-of-range Check Run ID leaves the claimed intent recoverable", %{conn: conn} do
    intent = commit_first_publish_intent!(conn)

    assert {:ok, %{status: "uncertain"}} =
             FleetCi.claim_publish_intent(conn, %{external_id: intent.external_id})

    maximum = 9_223_372_036_854_775_807
    confirmation = %{external_id: intent.external_id, github_check_run_id: maximum}

    assert {:error, :invalid_params} =
             FleetCi.mark_publish_succeeded(conn, %{
               confirmation
               | github_check_run_id: maximum + 1
             })

    assert {:ok, [%{status: "uncertain", github_check_run_id: nil, attempt_count: 1}]} =
             FleetCi.list_pending_publish_intents(conn)

    assert {:ok, %{status: "published", github_check_run_id: ^maximum}} =
             FleetCi.mark_publish_succeeded(conn, confirmation)
  end

  test "an unclaimed intent cannot record successful publication", %{conn: conn} do
    intent = commit_first_publish_intent!(conn)

    assert {:error, :invalid_publish_transition} =
             FleetCi.mark_publish_succeeded(conn, %{
               external_id: intent.external_id,
               github_check_run_id: 81_000
             })

    assert {:ok, [%{status: "pending", attempt_count: 0, github_check_run_id: nil}]} =
             FleetCi.list_pending_publish_intents(conn)
  end

  test "concurrent publishers receive one grant for the exact external ID",
       %{conn: conn, socket_dir: socket_dir} do
    intent = commit_first_publish_intent!(conn)

    other_conn =
      start_supervised!(
        {Postgrex, socket_dir: socket_dir, username: "tau_app", database: "tau_test"}
      )

    results =
      [conn, other_conn]
      |> Enum.map(fn connection ->
        Task.async(fn ->
          FleetCi.claim_publish_intent(connection, %{external_id: intent.external_id})
        end)
      end)
      |> Task.await_many()

    assert [{:ok, %{status: "uncertain", attempt_count: 1}}] =
             Enum.filter(results, &match?({:ok, _}, &1))

    assert [{:error, :invalid_publish_transition}] =
             Enum.filter(results, &match?({:error, _}, &1))

    assert {:ok, [%{external_id: external_id, status: "uncertain", attempt_count: 1}]} =
             FleetCi.list_pending_publish_intents(other_conn)

    assert external_id == intent.external_id
  end

  test "an uncertain older generation blocks a newer publish claim for the same job key",
       %{conn: conn} do
    first = commit_first_publish_intent!(conn)

    assert {:ok, %{status: "uncertain"}} =
             FleetCi.claim_publish_intent(conn, %{external_id: first.external_id})

    assert {:ok, :admitted, _} = FleetCi.admit(conn, policy("pol-v2"), rerequest_event(%{}))
    t6 = DateTime.add(first.created_at, 1, :second)
    assert {:ok, :claimed, lease} = FleetCi.claim_lease(conn, claim_opts("publisher-worker", t6))
    assert lease.generation == 2

    assert {:ok, :committed, second} =
             FleetCi.submit_verdict(conn, verdict_opts("publisher-worker", lease, "success", t6))

    assert {:error, :prior_publish_unresolved} =
             FleetCi.claim_publish_intent(conn, %{external_id: second.external_id})

    assert {:ok, [%{status: "uncertain"}, %{status: "pending", attempt_count: 0}]} =
             FleetCi.list_pending_publish_intents(conn)

    assert {:ok, %{status: "published", github_check_run_id: 81_001}} =
             FleetCi.mark_publish_succeeded(conn, %{
               external_id: first.external_id,
               github_check_run_id: 81_001
             })

    assert {:ok, %{status: "uncertain", attempt_count: 1}} =
             FleetCi.claim_publish_intent(conn, %{external_id: second.external_id})
  end

  defp commit_first_publish_intent!(conn) do
    gen = admit_gen1!(conn)
    register_tier!(conn, "publisher-worker", 1, gen.queued_at)

    {:ok, :claimed, lease} =
      FleetCi.claim_lease(conn, claim_opts("publisher-worker", gen.queued_at))

    {:ok, :committed, intent} =
      FleetCi.submit_verdict(
        conn,
        verdict_opts(
          "publisher-worker",
          lease,
          "success",
          DateTime.add(gen.queued_at, 5, :second)
        )
      )

    intent
  end

  test "outbox lifecycle pending -> uncertain -> published persists github_check_run_id and rejects invalid transitions",
       %{conn: conn} do
    gen1 = admit_gen1!(conn)
    t0 = gen1.queued_at
    register_tier!(conn, "w-tier1", 1, t0)
    assert {:ok, :claimed, l1} = FleetCi.claim_lease(conn, claim_opts("w-tier1", t0))

    t5 = DateTime.add(t0, 5, :second)

    assert {:ok, :committed, intent} =
             FleetCi.submit_verdict(conn, verdict_opts("w-tier1", l1, "success", t5))

    assert {:ok, [listed]} =
             FleetCi.list_pending_publish_intents(conn, %{repo_id: "acme/private-app"})

    assert listed.external_id == intent.external_id
    assert listed.status == "pending"

    t6 = DateTime.add(t0, 6, :second)

    assert {:ok, uncertain} =
             FleetCi.claim_publish_intent(conn, %{external_id: intent.external_id, now: t6})

    assert uncertain.status == "uncertain"
    assert uncertain.attempt_count == 1

    # Uncertain intents remain visible for external_id reconciliation
    assert {:ok, [still_visible]} = FleetCi.list_pending_publish_intents(conn)
    assert still_visible.external_id == intent.external_id
    assert still_visible.status == "uncertain"

    # Cannot mark uncertain twice
    assert {:error, :invalid_publish_transition} =
             FleetCi.claim_publish_intent(conn, %{external_id: intent.external_id, now: t6})

    t7 = DateTime.add(t0, 7, :second)

    assert {:ok, published} =
             FleetCi.mark_publish_succeeded(conn, %{
               external_id: intent.external_id,
               github_check_run_id: 987_654,
               now: t7
             })

    assert published.status == "published"
    assert published.github_check_run_id == 987_654
    assert published.attempt_count == 2
    assert {:ok, []} = FleetCi.list_pending_publish_intents(conn)

    # Already-published transition rejected
    assert {:error, :invalid_publish_transition} =
             FleetCi.mark_publish_succeeded(conn, %{
               external_id: intent.external_id,
               github_check_run_id: 987_654,
               now: t7
             })

    assert {:error, :unknown_publish_intent} =
             FleetCi.claim_publish_intent(conn, %{external_id: "missing", now: t7})
  end

  test "emits pg_notify on tau_fleet_ci_events for admission, pause/resume, lease expiry, and verdict commit",
       %{conn: conn, socket_dir: socket_dir} do
    notif_conn =
      start_supervised!(
        {Postgrex.Notifications,
         socket_dir: socket_dir, username: "tau_app", database: "tau_test"}
      )

    _ref = Postgrex.Notifications.listen!(notif_conn, "tau_fleet_ci_events")

    gen1 = admit_gen1!(conn)
    assert_receive {:notification, _, _, "tau_fleet_ci_events", admit_payload}, 1000
    assert JSON.decode!(admit_payload)["event"] == "admission"

    t0 = gen1.queued_at
    register_tier!(conn, "w-sse", 1, t0)

    {:ok, _} = FleetCi.pause_worker(conn, %{worker_id: "w-sse", now: t0})
    assert_receive {:notification, _, _, "tau_fleet_ci_events", pause_payload}, 1000
    assert JSON.decode!(pause_payload)["event"] == "worker_paused"

    {:ok, _} = FleetCi.resume_worker(conn, %{worker_id: "w-sse", now: t0})
    assert_receive {:notification, _, _, "tau_fleet_ci_events", resume_payload}, 1000
    assert JSON.decode!(resume_payload)["event"] == "worker_resumed"

    assert {:ok, :claimed, _l1} = FleetCi.claim_lease(conn, claim_opts("w-sse", t0))
    t30 = DateTime.add(t0, 30, :second)
    {:ok, _} = FleetCi.expire_leases(conn, %{now: t30})
    assert_receive {:notification, _, _, "tau_fleet_ci_events", expire_payload}, 1000
    decoded_expire = JSON.decode!(expire_payload)
    assert decoded_expire["event"] == "leases_expired"
    assert decoded_expire["expired_count"] == 1
    assert decoded_expire["paused_count"] == 0
    refute Map.has_key?(decoded_expire, "paused_workers")

    {:ok, _} = FleetCi.heartbeat_worker(conn, %{worker_id: "w-sse", now: t30})
    assert {:ok, :claimed, l2} = FleetCi.claim_lease(conn, claim_opts("w-sse", t30))

    assert {:ok, :committed, _} =
             FleetCi.submit_verdict(
               conn,
               verdict_opts("w-sse", l2, "success", DateTime.add(t30, 5, :second))
             )

    assert_receive {:notification, _, _, "tau_fleet_ci_events", verdict_payload}, 1000
    decoded = JSON.decode!(verdict_payload)
    assert decoded["event"] == "verdict_committed"
    assert decoded["verdict"] == "success"
  end
end
