defmodule Tau.Adapters.JournalPostgresTest do
  use ExUnit.Case, async: false

  alias Tau.App.Journal
  alias Tau.Test.PgCluster

  @fixture_path Path.expand("../../../../schemas/conformance/journal.json", __DIR__)

  setup_all do
    cluster = PgCluster.start!()
    Journal.migrate!(cluster.conn)
    fixture = @fixture_path |> File.read!() |> JSON.decode!()

    on_exit(fn -> PgCluster.stop!(cluster) end)

    {:ok, conn: cluster.conn, fixture: fixture}
  end

  setup %{conn: conn} do
    Postgrex.query!(
      conn,
      "TRUNCATE journal_verdicts, journal_outbox, journal_records RESTART IDENTITY",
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

  test "idempotent capture, duplicate record_id rejection, and atomic outbox", %{
    conn: conn,
    fixture: fixture
  } do
    case_data = Enum.find(fixture["cases"], &(&1["id"] == "idempotent_capture"))
    rec = case_data["record"]

    assert {:ok, :captured, 1} = Journal.capture(conn, rec)
    assert {:ok, :duplicate} = Journal.capture(conn, rec)
    assert Journal.pending_outbox(conn) == [1]

    same_id_new_hash = Map.put(rec, "content_hash", String.duplicate("c", 64))
    assert {:error, :duplicate_record_id} = Journal.capture(conn, same_id_new_hash)
    assert {:error, :invalid_record} = Journal.capture(conn, %{"bad" => true})

    assert :ok = Journal.mark_outbox_published(conn, 1)
    assert Journal.pending_outbox(conn) == []
    assert {:error, :not_pending} = Journal.mark_outbox_published(conn, 1)
  end

  test "Postgres RLS enforces visibility isolation on query/2", %{conn: conn, fixture: fixture} do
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

    none_rows = Journal.query(conn, [])
    assert none_rows == []
  end

  test "pinned verdict integrity requires existing records and preserves validator_revision", %{
    conn: conn
  } do
    rec_v1 = public_record(String.duplicate("a", 64), "jrec_01h2xcejqtf2nbrexx3vqjhp92")
    rec_v2 = public_record(String.duplicate("d", 64), "jrec_01h2xcejqtf2nbrexx3vqjhp93")

    assert {:ok, :captured, 1} = Journal.capture(conn, rec_v1)

    pin_v1 = {rec_v1["subject"], rec_v1["content_hash"]}
    pin_missing = {rec_v2["subject"], rec_v2["content_hash"]}

    assert {:error, :missing_pinned_subject} =
             Journal.pin_verdict(conn, "verd_missing", "rev_1", [pin_missing])

    assert :ok = Journal.pin_verdict(conn, "verd_01", "rev_1", [pin_v1])
    assert {:ok, :captured, 2} = Journal.capture(conn, rec_v2)

    assert [%{verdict_id: "verd_01", validator_revision: "rev_1", pinned_subjects: [pin]}] =
             Journal.verdicts(conn)

    assert pin["content_hash"] == rec_v1["content_hash"]
    assert length(Journal.query(conn, ["public"])) == 2
  end
end
