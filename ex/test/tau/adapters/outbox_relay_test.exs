defmodule Tau.Adapters.OutboxRelayTest do
  use ExUnit.Case, async: false

  alias Tau.Composition.Journal
  alias Tau.Entrypoints.Journal.Supervisor, as: JournalSupervisor
  alias Tau.Test.PgCluster

  setup_all do
    cluster = PgCluster.start!()
    Journal.migrate!(cluster.conn)

    on_exit(fn -> PgCluster.stop!(cluster) end)

    {:ok, conn: cluster.conn, socket_dir: cluster.socket_dir}
  end

  setup %{conn: conn} do
    Postgrex.query!(
      conn,
      "TRUNCATE journal_verdicts, journal_checkpoints, journal_outbox, journal_records RESTART IDENTITY",
      []
    )

    :ok
  end

  defp sample_record(record_id, hash) do
    %{
      "schema_version" => "1.0.0",
      "journal_seq" => 1,
      "record_id" => record_id,
      "subject" => %{
        "visibility" => "public",
        "repo" => "e0da/tau",
        "kind" => "issue",
        "external_id" => "403"
      },
      "content_hash" => hash,
      "source_updated_at" => "2026-12-12T10:00:00Z",
      "observed_at" => "2026-12-12T10:00:01Z",
      "payload" => %{"title" => "Outbox relay test"}
    }
  end

  test "relays captured records immediately via LISTEN/NOTIFY under OTP supervisor", %{
    conn: conn,
    socket_dir: socket_dir
  } do
    test_pid = self()
    relay_name = :"notif_relay_#{System.unique_integer([:positive])}"

    notif =
      start_supervised!(
        {Postgrex.Notifications,
         socket_dir: socket_dir, username: "tau_app", database: "tau_test"}
      )

    _sup =
      start_supervised!(
        {JournalSupervisor,
         conn: conn,
         notifications_conn: notif,
         relay_name: relay_name,
         sweep_interval_ms: 60_000,
         publish_fn: fn seq ->
           send(test_pid, {:published, seq})
           :ok
         end}
      )

    assert {:ok, :captured, 1} =
             Journal.capture(
               conn,
               sample_record("jrec_01h2xcejqtf2nbrexx3vqjhp71", String.duplicate("a", 64))
             )

    assert_receive {:published, 1}, 2_000
    # Synchronize with the same relay after it finishes handling the notification
    assert Journal.sweep_outbox(relay_name) == []
    assert Journal.pending_outbox(conn) == []
  end

  test "retries failed publish on sweep and marks published only after success", %{conn: conn} do
    {:ok, attempts} = Agent.start_link(fn -> 0 end)
    on_exit(fn -> if Process.alive?(attempts), do: Agent.stop(attempts) end)

    relay_name = :"retry_relay_#{System.unique_integer([:positive])}"

    _sup =
      start_supervised!(
        {JournalSupervisor,
         name: :"sup_#{System.unique_integer([:positive])}",
         relay_name: relay_name,
         conn: conn,
         sweep_interval_ms: 60_000,
         publish_fn: fn _seq ->
           n = Agent.get_and_update(attempts, fn c -> {c + 1, c + 1} end)
           if n == 1, do: {:error, :bus_down}, else: :ok
         end}
      )

    assert {:ok, :captured, 1} =
             Journal.capture(
               conn,
               sample_record("jrec_01h2xcejqtf2nbrexx3vqjhp72", String.duplicate("b", 64))
             )

    # First sweep fails publish and leaves the outbox row pending
    assert Journal.sweep_outbox(relay_name) == []
    assert Journal.pending_outbox(conn) == [1]

    # Second sweep retries, succeeds, and marks the outbox row published
    assert Journal.sweep_outbox(relay_name) == [1]
    assert Journal.pending_outbox(conn) == []
    assert Agent.get(attempts, & &1) == 2

    # Periodic :sweep timer message path also stays clean with no pending rows
    send(Process.whereis(relay_name), :sweep)
    assert Journal.sweep_outbox(relay_name) == []
  end
end
