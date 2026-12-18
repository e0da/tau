"""Tests for `tau dashboard publish` (schemas, domain parsing, CUE validation, atomic FS writes)."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from tau.app.dashboard import publish
from tau.contracts.dashboard import DashboardPublishError
from tau.domain.dashboard import parse_key, parse_record_stream
from tau.entrypoints.cli import main

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "schemas" / "conformance" / "dashboard-state"


def _load_fixture(name: str) -> dict[str, object]:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


def test_parse_record_stream_supports_single_object_array_and_jsonl() -> None:
    rec_a = {"key": "decision/d1", "kind": "decision"}
    rec_b = {"key": "bug/b1", "kind": "bug"}
    assert parse_record_stream("") == []
    assert parse_record_stream(json.dumps(rec_a, indent=2)) == [rec_a]
    assert parse_record_stream(json.dumps([rec_a, rec_b])) == [rec_a, rec_b]
    assert parse_record_stream(f"{json.dumps(rec_a)}\n\n{json.dumps(rec_b)}\n") == [rec_a, rec_b]


def test_parse_record_stream_rejects_invalid_json_and_non_objects() -> None:
    with pytest.raises(DashboardPublishError):
        parse_record_stream("{bad json")
    with pytest.raises(DashboardPublishError):
        parse_record_stream('"just a string"')
    with pytest.raises(DashboardPublishError):
        parse_record_stream('{"a": 1}\n[1, 2]\n')


def test_parse_key_rejects_traversal_and_unknown_kinds() -> None:
    assert parse_key("decision/dec-001") == ("decision", "dec-001")
    assert parse_key("pr/e0da__tau__541") == ("pr", "e0da__tau__541")
    with pytest.raises(DashboardPublishError):
        parse_key("decision/../escape")
    with pytest.raises(DashboardPublishError):
        parse_key("unknown/abc")
    with pytest.raises(DashboardPublishError):
        parse_key(123)


def test_publish_validates_with_cue_and_writes_atomically(tmp_path: Path) -> None:
    decision = _load_fixture("decision-valid.json")
    pr = _load_fixture("pr-valid.json")
    bug = _load_fixture("bug-valid.json")
    jsonl = "\n".join(json.dumps(r) for r in (decision, pr, bug))

    result = publish(jsonl, state_dir=tmp_path)
    assert result.written == 3
    assert result.deleted == 0

    assert (tmp_path / "decision" / "dec-001.json").exists()
    assert (tmp_path / "pr" / "e0da__tau__541.json").exists()
    assert (tmp_path / "bug" / "linear__ENG-101.json").exists()
    loaded = json.loads((tmp_path / "pr" / "e0da__tau__541.json").read_text(encoding="utf-8"))
    assert loaded["data"]["owner"] == "tau-543-dashboard"
    assert loaded["data"]["checks"] == ["test / py-unit", "lint / ruff"]


def test_publish_rejects_invalid_tier(tmp_path: Path) -> None:
    bad = _load_fixture("decision-valid.json")
    raw_data = bad["data"]
    assert isinstance(raw_data, dict)
    bad["data"] = {**raw_data, "tier": "P0"}

    with pytest.raises(DashboardPublishError, match="schema validation failed"):
        publish(json.dumps(bad), state_dir=tmp_path)
    assert not (tmp_path / "decision" / "dec-001.json").exists()


def test_publish_tombstone_deletes_record_idempotently(tmp_path: Path) -> None:
    bug = _load_fixture("bug-valid.json")
    publish(json.dumps(bug), state_dir=tmp_path)
    target = tmp_path / "bug" / "linear__ENG-101.json"
    assert target.exists()

    tombstone = {"key": "bug/linear__ENG-101", "deleted": True}
    res = publish(json.dumps(tombstone), state_dir=tmp_path)
    assert res.written == 0
    assert res.deleted == 1
    assert not target.exists()

    # Deleting a second time is idempotent.
    res2 = publish(json.dumps(tombstone), state_dir=tmp_path)
    assert res2.deleted == 1


def test_publish_merge_patch_resolves_existing_decision(tmp_path: Path) -> None:
    decision = _load_fixture("decision-valid.json")
    publish(json.dumps(decision), state_dir=tmp_path)

    resolve_patch = {
        "key": "decision/dec-001",
        "updated_at": "2026-12-18T23:00:00Z",
        "data": {"status": "resolved"},
    }
    res = publish(json.dumps(resolve_patch), state_dir=tmp_path)
    assert res.written == 1

    stored = json.loads((tmp_path / "decision" / "dec-001.json").read_text(encoding="utf-8"))
    assert stored["data"]["status"] == "resolved"
    assert stored["data"]["headline"] == "Approve stack #542 merge point"
    assert stored["updated_at"] == "2026-12-18T23:00:00Z"


def test_publish_rejects_decision_with_more_than_3_rows(tmp_path: Path) -> None:
    bad = _load_fixture("decision-valid.json")
    raw_data = bad["data"]
    assert isinstance(raw_data, dict)
    bad["data"] = {
        **raw_data,
        "rows": [{"label": f"R{i}", "value": f"V{i}"} for i in range(4)],
    }
    with pytest.raises(DashboardPublishError, match="schema validation failed"):
        publish(json.dumps(bad), state_dir=tmp_path)


def test_publish_snapshot_isolates_by_source_and_handles_empty_stdin(tmp_path: Path) -> None:
    pr_a1 = {**_load_fixture("pr-valid.json"), "key": "pr/e0da__tau__541", "source": "source-a"}
    pr_a2 = {**pr_a1, "key": "pr/e0da__tau__542", "source": "source-a"}
    pr_b1 = {**pr_a1, "key": "pr/e0da__tau__999", "source": "source-b"}
    decision = _load_fixture("decision-valid.json")
    publish("\n".join(json.dumps(r) for r in (pr_a1, pr_a2, pr_b1, decision)), state_dir=tmp_path)

    # Snapshot source-a/pr with pr_a1 -> pr_a2 deleted; source-b and decision stay untouched.
    res = publish(json.dumps(pr_a1), state_dir=tmp_path, snapshot="source-a/pr")
    assert res.written == 1
    assert res.deleted == 1
    assert (tmp_path / "pr" / "e0da__tau__541.json").exists()
    assert not (tmp_path / "pr" / "e0da__tau__542.json").exists()
    assert (tmp_path / "pr" / "e0da__tau__999.json").exists()
    assert (tmp_path / "decision" / "dec-001.json").exists()

    # Empty stdin clears all remaining source-a/pr records while keeping source-b/pr untouched.
    res_empty = publish("", state_dir=tmp_path, snapshot="source-a/pr")
    assert res_empty.written == 0
    assert res_empty.deleted == 1
    assert not (tmp_path / "pr" / "e0da__tau__541.json").exists()
    assert (tmp_path / "pr" / "e0da__tau__999.json").exists()

    # Source mismatch in batch is rejected without mutating state.
    with pytest.raises(DashboardPublishError, match="does not match --snapshot source"):
        publish(json.dumps(pr_b1), state_dir=tmp_path, snapshot="source-a/pr")
    assert (tmp_path / "pr" / "e0da__tau__999.json").exists()


def test_cli_dashboard_publish_reads_stdin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    decision = _load_fixture("decision-valid.json")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(decision)))

    with pytest.raises(SystemExit) as exc:
        main(["dashboard", "publish", "--state-dir", str(tmp_path)])
    assert exc.value.code == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"written": 1, "deleted": 0}
    assert (tmp_path / "decision" / "dec-001.json").exists()


def test_publish_accepts_private_scoped_visibility(tmp_path: Path) -> None:
    decision = {**_load_fixture("decision-valid.json"), "visibility": "private:personal"}
    pr = {**_load_fixture("pr-valid.json"), "visibility": "private:demo"}
    jsonl = "\n".join(json.dumps(r) for r in (decision, pr))

    result = publish(jsonl, state_dir=tmp_path)
    assert result.written == 2
    assert (tmp_path / "decision" / "dec-001.json").exists()
    assert (tmp_path / "pr" / "e0da__tau__541.json").exists()


def test_publish_accepts_null_weight_reason_on_pr(tmp_path: Path) -> None:
    pr = _load_fixture("pr-valid.json")
    raw_data = pr["data"]
    assert isinstance(raw_data, dict)
    pr["data"] = {**raw_data, "weight_reason": None}

    result = publish(json.dumps(pr), state_dir=tmp_path)
    assert result.written == 1
    loaded = json.loads((tmp_path / "pr" / "e0da__tau__541.json").read_text(encoding="utf-8"))
    assert loaded["data"]["weight_reason"] is None


def test_publish_accepts_none_ci_on_pr(tmp_path: Path) -> None:
    pr = _load_fixture("pr-valid.json")
    raw_data = pr["data"]
    assert isinstance(raw_data, dict)
    pr["data"] = {**raw_data, "ci": "none"}

    result = publish(json.dumps(pr), state_dir=tmp_path)
    assert result.written == 1
    loaded = json.loads((tmp_path / "pr" / "e0da__tau__541.json").read_text(encoding="utf-8"))
    assert loaded["data"]["ci"] == "none"
