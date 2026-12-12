defmodule Tau.Domain.JournalTest do
  use ExUnit.Case, async: true

  alias Tau.Domain.Journal

  @fixture_path Path.expand("../../../../schemas/conformance/journal.json", __DIR__)

  setup_all do
    fixture = @fixture_path |> File.read!() |> JSON.decode!()
    {:ok, fixture: fixture}
  end

  defp public_record(
         hash \\ String.duplicate("a", 64),
         record_id \\ "jrec_01h2xcejqtf2nbrexx3vqjhp41"
       ) do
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
      "payload" => %{"title" => "Durable journal"}
    }
  end

  test "idempotent capture deduplicates by {subject, content_hash} and advances checkpoint monotonically",
       %{fixture: fixture} do
    case_data = Enum.find(fixture["cases"], &(&1["id"] == "idempotent_capture"))
    rec = case_data["record"]

    state0 = Journal.new()
    assert state0.checkpoint == 0
    assert state0.next_seq == 1

    assert {:ok, :captured, seq1, state1} = Journal.capture(state0, rec)
    assert seq1 == 1
    assert state1.checkpoint == 1
    assert state1.next_seq == 2
    assert Map.get(state1.outbox, 1) == :pending

    assert {:ok, :duplicate, ^state1} = Journal.capture(state1, rec)
    assert length(Journal.query(state1, ["public"])) == case_data["expect_count_after_duplicate"]
  end

  test "rejects invalid records and duplicate record_ids for distinct revisions" do
    state0 = Journal.new()
    bad = put_in(public_record(), ["subject", "kind"], "unknown")
    assert {:error, :invalid_record} = Journal.capture(state0, bad)

    {:ok, :captured, 1, state1} =
      Journal.capture(state0, public_record(String.duplicate("a", 64)))

    same_id_new_hash = public_record(String.duplicate("c", 64), "jrec_01h2xcejqtf2nbrexx3vqjhp41")
    assert {:error, :duplicate_record_id} = Journal.capture(state1, same_id_new_hash)

    # Same record_id in a different visibility is allowed (scoped per visibility)
    priv_same_id = put_in(same_id_new_hash, ["subject", "visibility"], "private:acme")
    assert {:ok, :captured, 2, _state2} = Journal.capture(state1, priv_same_id)
  end

  test "two-phase outbox relay handles crash-between-publish-and-ack with idempotent logical effect" do
    {:ok, :captured, 1, state1} = Journal.capture(Journal.new(), public_record())

    # First send succeeds on wire, then relay crashes before acking outbox
    assert {:ok, state2} = Journal.send_to_bus(state1, 1)
    assert length(state2.bus_wire_log) == 1
    assert MapSet.size(state2.bus_logical) == 1
    assert Map.get(state2.outbox, 1) == :pending

    # Retry after restart sends a duplicate wire frame, logical effect stays idempotent
    assert {:ok, state3} = Journal.send_to_bus(state2, 1)
    assert length(state3.bus_wire_log) == 2
    assert MapSet.size(state3.bus_logical) == 1

    # Ack marks outbox published
    assert {:ok, state4} = Journal.mark_outbox_published(state3, 1)
    assert Map.get(state4.outbox, 1) == :published

    # Unknown or already-published sequences are rejected cleanly
    assert {:error, :not_pending} = Journal.send_to_bus(state4, 1)
    assert {:error, :not_pending} = Journal.send_to_bus(state4, 99)
    assert {:error, :not_sent} = Journal.mark_outbox_published(state1, 1)
    assert {:error, :not_pending} = Journal.mark_outbox_published(state4, 1)
  end

  test "visibility isolation hides private records from public readers", %{fixture: fixture} do
    case_data = Enum.find(fixture["cases"], &(&1["id"] == "visibility_isolation"))
    priv = case_data["private_record"]

    {:ok, :captured, 1, state1} = Journal.capture(Journal.new(), public_record())
    {:ok, :captured, 2, state2} = Journal.capture(state1, priv)

    public_only = Journal.query(state2, case_data["reader_visibilities"])
    assert length(public_only) == 1
    assert Enum.all?(public_only, &(&1["subject"]["visibility"] == "public"))

    private_only =
      Journal.query(state2, case_data["reader_visibilities"])
      |> Enum.filter(&(&1["subject"]["visibility"] == "private:acme"))

    assert length(private_only) == case_data["expect_visible_count"]

    both = Journal.query(state2, ["public", "private:acme"])
    assert length(both) == 2
  end

  test "pinned verdict integrity requires existing records, records validator_revision, and preserves history" do
    rec_v1 = public_record(String.duplicate("a", 64), "jrec_01h2xcejqtf2nbrexx3vqjhp41")
    rec_v2 = public_record(String.duplicate("c", 64), "jrec_01h2xcejqtf2nbrexx3vqjhp43")

    {:ok, :captured, 1, state1} = Journal.capture(Journal.new(), rec_v1)

    pin_v1 = {rec_v1["subject"], rec_v1["content_hash"]}
    pin_missing = {rec_v2["subject"], rec_v2["content_hash"]}

    assert {:error, :missing_pinned_subject} =
             Journal.pin_verdict(state1, "verd_missing", "rev_1", [pin_missing])

    assert {:ok, state2} = Journal.pin_verdict(state1, "verd_01", "rev_1", [pin_v1])
    assert {:ok, :captured, 2, state3} = Journal.capture(state2, rec_v2)

    # Both v1 (pinned by verd_01) and v2 remain intact in the append-only journal
    assert Journal.has_record?(state3, rec_v1["subject"], rec_v1["content_hash"])
    assert Journal.has_record?(state3, rec_v2["subject"], rec_v2["content_hash"])

    assert [%{verdict_id: "verd_01", validator_revision: "rev_1", pinned_subjects: [^pin_v1]}] =
             state3.verdicts
  end
end
