defmodule Tau.Adapters.JournalPostgresTest do
  use ExUnit.Case, async: false

  alias Tau.Composition.Journal
  alias Tau.Test.PgCluster

  @fixture_path Path.expand("../../../../schemas/conformance/journal.json", __DIR__)

  setup_all do
    cluster = PgCluster.start!()
    Journal.migrate!(cluster.conn)
    fixture = @fixture_path |> File.read!() |> JSON.decode!()

    on_exit(fn -> PgCluster.stop!(cluster) end)

    {:ok, conn: cluster.conn, socket_dir: cluster.socket_dir, fixture: fixture}
  end

  setup %{conn: conn} do
    Postgrex.query!(
      conn,
      "TRUNCATE journal_verdicts, journal_checkpoints, journal_outbox, journal_records RESTART IDENTITY",
      []
    )

    :ok
  end

  defp public_record(hash, record_id) do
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
      "delivery_id" => "gh-deliv-pg-1",
      "payload" => %{"title" => "Postgres journal record"}
    }
  end

  test "idempotent capture, monotonic checkpoint, duplicate record_id rejection, and atomic outbox",
       %{conn: conn, fixture: fixture} do
    case_data = Enum.find(fixture["cases"], &(&1["id"] == "idempotent_capture"))
    rec = case_data["record"]

    assert Journal.checkpoint(conn, "public", ["public"]) == 0
    assert {:ok, :captured, 1} = Journal.capture(conn, rec)
    assert Journal.checkpoint(conn, "public", ["public"]) == 1
    assert {:ok, :duplicate} = Journal.capture(conn, rec)
    assert Journal.checkpoint(conn, "public", ["public"]) == 1
    assert Journal.pending_outbox(conn) == [1]

    same_id_new_hash = Map.put(rec, "content_hash", String.duplicate("c", 64))
    assert {:error, :duplicate_record_id} = Journal.capture(conn, same_id_new_hash)
    assert Journal.checkpoint(conn, "public", ["public"]) == 1
    assert {:error, :invalid_record} = Journal.capture(conn, %{"bad" => true})

    assert :ok = Journal.mark_outbox_published(conn, 1)
    assert Journal.pending_outbox(conn) == []
    assert {:error, :not_pending} = Journal.mark_outbox_published(conn, 1)
  end

  test "concurrent logical replay across two connections returns :duplicate, not :duplicate_record_id",
       %{conn: conn, socket_dir: socket_dir} do
    conn2 =
      start_supervised!(
        {Postgrex, socket_dir: socket_dir, username: "tau_app", database: "tau_test"}
      )

    rec1 = public_record(String.duplicate("a", 64), "jrec_01h2xcejqtf2nbrexx3vqjhp81")
    rec2 = public_record(String.duplicate("a", 64), "jrec_01h2xcejqtf2nbrexx3vqjhp82")

    t1 = Task.async(fn -> Journal.capture(conn, rec1) end)
    t2 = Task.async(fn -> Journal.capture(conn2, rec2) end)
    results = Enum.sort([Task.await(t1), Task.await(t2)])

    assert results == [{:ok, :duplicate}, {:ok, :captured, 1}]
    assert length(Journal.query(conn, ["public"])) == 1
  end

  test "Postgres RLS enforces visibility isolation on both records and verdicts", %{
    conn: conn,
    fixture: fixture
  } do
    case_data = Enum.find(fixture["cases"], &(&1["id"] == "visibility_isolation"))
    priv = case_data["private_record"]
    pub = public_record(String.duplicate("a", 64), "jrec_01h2xcejqtf2nbrexx3vqjhp91")

    assert {:ok, :captured, 1} = Journal.capture(conn, pub)
    assert {:ok, :captured, 2} = Journal.capture(conn, priv)

    public_rows = Journal.query(conn, case_data["reader_visibilities"])
    assert length(public_rows) == 1
    assert hd(public_rows)["record_id"] == pub["record_id"]

    both_rows = Journal.query(conn, ["public", "private:acme"])
    assert length(both_rows) == 2

    assert Journal.query(conn, []) == []

    # Public reader cannot see private checkpoint or pin a private record in a public verdict
    assert Journal.checkpoint(conn, "private:acme", ["public"]) == 0
    assert Journal.checkpoint(conn, "private:acme", ["public", "private:acme"]) == 2

    priv_pin = {priv["subject"], priv["content_hash"]}

    assert {:error, :missing_pinned_subject} =
             Journal.pin_verdict(conn, "verd_leak", "public", "rev_1", [priv_pin])

    assert :ok = Journal.pin_verdict(conn, "verd_priv", "private:acme", "rev_1", [priv_pin])
    assert Journal.verdicts(conn, ["public"]) == []

    assert [%{verdict_id: "verd_priv", visibility: "private:acme"}] =
             Journal.verdicts(conn, ["public", "private:acme"])
  end

  test "pinned verdict integrity requires valid visibility, existing records, and preserves validator_revision",
       %{conn: conn} do
    rec_v1 = public_record(String.duplicate("a", 64), "jrec_01h2xcejqtf2nbrexx3vqjhp92")
    rec_v2 = public_record(String.duplicate("d", 64), "jrec_01h2xcejqtf2nbrexx3vqjhp93")

    assert {:ok, :captured, 1} = Journal.capture(conn, rec_v1)

    pin_v1 = {rec_v1["subject"], rec_v1["content_hash"]}
    pin_missing = {rec_v2["subject"], rec_v2["content_hash"]}

    assert {:error, :invalid_visibility} =
             Journal.pin_verdict(conn, "verd_bad_vis", "invalid", "rev_1", [pin_v1])

    assert {:error, :missing_pinned_subject} =
             Journal.pin_verdict(conn, "verd_missing", "public", "rev_1", [pin_missing])

    assert :ok = Journal.pin_verdict(conn, "verd_01", "public", "rev_1", [pin_v1])
    assert {:ok, :captured, 2} = Journal.capture(conn, rec_v2)

    assert [
             %{
               verdict_id: "verd_01",
               visibility: "public",
               validator_revision: "rev_1",
               pinned_subjects: [pin]
             }
           ] = Journal.verdicts(conn, ["public"])

    assert pin["content_hash"] == rec_v1["content_hash"]
    assert length(Journal.query(conn, ["public"])) == 2
  end

  test "migrate!/1 upgrades legacy Stage 4B global record_id constraint without losing records",
       %{
         conn: conn
       } do
    # Simulate legacy Stage 4B table with global record_id uniqueness and an existing private record
    Postgrex.query!(
      conn,
      "ALTER TABLE journal_records DROP CONSTRAINT IF EXISTS journal_records_visibility_record_id_key",
      []
    )

    Postgrex.query!(
      conn,
      "ALTER TABLE journal_records ADD CONSTRAINT journal_records_record_id_key UNIQUE (record_id)",
      []
    )

    priv =
      public_record(String.duplicate("b", 64), "jrec_01h2xcejqtf2nbrexx3vqjhp99")
      |> put_in(["subject", "visibility"], "private:acme")

    assert {:ok, :captured, 1} = Journal.capture(conn, priv)

    # Rerunning migrate!/1 replaces the global constraint while retaining the existing record
    assert :ok = Journal.migrate!(conn)

    pub_same_id = public_record(String.duplicate("c", 64), "jrec_01h2xcejqtf2nbrexx3vqjhp99")
    assert {:ok, :captured, 2} = Journal.capture(conn, pub_same_id)
    assert length(Journal.query(conn, ["public", "private:acme"])) == 2
  end
end
