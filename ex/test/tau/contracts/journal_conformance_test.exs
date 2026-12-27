defmodule Tau.Contracts.JournalConformanceTest do
  use ExUnit.Case, async: true

  alias Tau.Contracts.Journal

  @fixture_path Path.expand("../../../../schemas/conformance/journal.json", __DIR__)

  setup_all do
    fixture = @fixture_path |> File.read!() |> JSON.decode!()
    {:ok, fixture: fixture}
  end

  test "loads canonical journal conformance fixture", %{fixture: fixture} do
    assert fixture["schema_version"] == "1.0.0"
    assert fixture["derived_from"] == "models/journal/journal.qnt"
    assert is_list(fixture["cases"])
    assert length(fixture["cases"]) >= 5
  end

  test "validates every conformance case against Journal.valid_record?/1", %{fixture: fixture} do
    for case_data <- fixture["cases"] do
      record = case_data["record"] || case_data["private_record"]
      expected = case_data["expect_valid"]

      assert Journal.valid_record?(record) == expected,
             "case #{case_data["id"]}: expected valid_record?=#{expected}"
    end
  end

  test "idempotent_capture case deduplicates by {subject, content_hash}", %{fixture: fixture} do
    case_data = Enum.find(fixture["cases"], &(&1["id"] == "idempotent_capture"))
    record = case_data["record"]

    records =
      [record, record]
      |> Enum.uniq_by(&Journal.idempotency_key/1)

    assert length(records) == case_data["expect_count_after_duplicate"]
  end

  test "visibility_isolation case hides private records from public readers", %{fixture: fixture} do
    case_data = Enum.find(fixture["cases"], &(&1["id"] == "visibility_isolation"))
    private_record = case_data["private_record"]
    reader_visibilities = case_data["reader_visibilities"]

    visible =
      [private_record]
      |> Enum.filter(&Journal.visible_to?(&1, reader_visibilities))

    assert length(visible) == case_data["expect_visible_count"]
  end

  test "accepts rollout_state as a valid journal subject kind" do
    subject = %{
      "visibility" => "public",
      "repo" => "e0da/tau",
      "kind" => "rollout_state",
      "external_id" => "rollout:rollout_policy.default_managed:target.control_plane_journal"
    }

    assert Journal.valid_subject?(subject)

    record = %{
      "schema_version" => "1.0.0",
      "journal_seq" => 1,
      "record_id" => "jrec_rollout_state_001",
      "subject" => subject,
      "content_hash" => String.duplicate("a", 64),
      "source_updated_at" => "2026-12-27T00:00:00Z",
      "observed_at" => "2026-12-27T00:00:00Z",
      "payload" => %{
        "target_id" => "target.control_plane_journal",
        "current_release" => "1.0.0",
        "last_known_good" => "1.0.0",
        "healthy" => true,
        "quarantined_releases" => []
      }
    }

    assert Journal.valid_record?(record)
  end

  test "rejects malformed non-map inputs cleanly" do
    refute Journal.valid_visibility?(123)
    refute Journal.valid_subject?("not-a-map")
    refute Journal.valid_record?(nil)
    refute Journal.visible_to?(%{}, ["public"])
  end
end
