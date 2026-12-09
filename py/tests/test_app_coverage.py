"""Behavior tests covering uncovered tau.app modules on main (zero subprocess/network IO)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tau.app import ci, docs, mail, pr, release, repo
from tau.domain.ci_stats import CITelemetryEvent
from tau.domain.docs import GovernedDoc
from tau.domain.release import CommitEntry, SemVer


def test_repo_find_root_locates_ancestor_or_raises(tmp_path: Path) -> None:
    (tmp_path / "mise.toml").write_text("", encoding="utf-8")
    (tmp_path / "schemas").mkdir()
    nested = tmp_path / "a" / "b"
    nested.mkdir(parents=True)
    assert repo.find_root(nested) == tmp_path

    isolated = tmp_path.parent / f"{tmp_path.name}_no_root"
    isolated.mkdir(exist_ok=True)
    try:
        with pytest.raises(FileNotFoundError, match="Could not locate tau repo root"):
            repo.find_root(isolated)
    finally:
        isolated.rmdir()


def test_pr_merge_and_ready_forward_pr_number(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, int]] = []

    def _merge(n: int) -> int:
        calls.append(("merge", n))
        return 0

    def _ready(n: int) -> int:
        calls.append(("ready", n))
        return 1

    monkeypatch.setattr(pr, "merge_stack_guarded", _merge)
    monkeypatch.setattr(pr, "ready_pr_guarded", _ready)
    assert pr.merge(42) == 0
    assert pr.ready(99) == 1
    assert calls == [("merge", 42), ("ready", 99)]


def test_ci_stats_and_emit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    events = [
        CITelemetryEvent("1", "CI", "check", "pr", "success", 1200, "2026-12-08T00:00:00Z"),
        CITelemetryEvent("2", "CI", "check", "pr", "failure", 1800, "2026-12-08T00:01:00Z"),
    ]
    fetched: list[tuple[str, int]] = []

    def _fetch(r: str, lim: int) -> list[CITelemetryEvent]:
        fetched.append((r, lim))
        return events

    emitted: list[tuple[Path, int, Path]] = []

    def _emit(r: Path, s: int, o: Path) -> Path:
        emitted.append((r, s, o))
        return o

    monkeypatch.setattr(ci, "fetch_recent_telemetry", _fetch)
    table = ci.stats(repo="org/custom", limit=5)
    assert fetched == [("org/custom", 5)]
    assert "check" in table and "50.0%" in table

    monkeypatch.setattr(ci, "emit_telemetry_event", _emit)
    out = ci.emit(tmp_path, start_ms=100, output=".tau-cache/t.jsonl")
    assert out == tmp_path / ".tau-cache/t.jsonl"
    assert emitted == [(tmp_path, 100, tmp_path / ".tau-cache/t.jsonl")]


def test_docs_check_and_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "docs").mkdir()
    good = GovernedDoc(
        id="adr-0001",
        kind="adr",
        status="accepted",
        title="One",
        path="docs/adr/0001-one.md",
    )

    def _load_good(_r: Path, _s: Path) -> tuple[list[GovernedDoc], list[str]]:
        return [good], []

    monkeypatch.setattr(docs, "load_governed_docs", _load_good)

    stale = docs.check(tmp_path)
    assert stale.stale is True and stale.ok is False

    written = docs.index(tmp_path)
    assert written.ok is True and (tmp_path / "docs" / "INDEX.md").is_file()

    fresh = docs.check(tmp_path)
    assert fresh.ok is True and fresh.stale is False

    bad = GovernedDoc(
        id="adr-0002",
        kind="adr",
        status="accepted",
        title="Bad",
        path="docs/adr/0002-bad.md",
        depends_on=("missing-id",),
    )

    def _load_bad(_r: Path, _s: Path) -> tuple[list[GovernedDoc], list[str]]:
        return [good, bad], []

    monkeypatch.setattr(docs, "load_governed_docs", _load_bad)
    err = docs.check(tmp_path)
    assert err.ok is False and any("missing-id" in e for e in err.errors)
    assert docs.index(tmp_path).ok is False


def test_release_plan_formula_and_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _latest(_r: Path, _p: str, *, exclude_tag: str | None = None) -> tuple[str, SemVer]:
        _ = exclude_tag
        return ("tau/v1.0.0", SemVer(1, 0, 0))

    def _commits(_r: Path, _s: str | None, _p: str) -> list[CommitEntry]:
        return [CommitEntry("feat", "cli", "new thing", breaking=False)]

    def _scripts(_r: Path) -> tuple[str, dict[str, str]]:
        return ("Demo", {"tau": "m:f"})

    def _tmpl(name: str) -> str:
        if "formula" in name:
            return (
                'class ${class_name} < Formula\n  desc "${description}"\n'
                '  url "${sdist_url}"\n${resources_block}end\n'
            )
        return ""

    def _build(
        _r: Path, *, tag: str, out_dir: Path, notes_out: Path, repo: str = "e0da/tau"
    ) -> tuple[Path, Path]:
        _ = repo
        return out_dir / f"{tag}.rb", notes_out

    monkeypatch.setattr(release, "latest_package_tag", _latest)
    monkeypatch.setattr(release, "commits_since", _commits)
    assert "1.1.0" in release.plan(tmp_path, "tau")
    assert "2.0.0" in release.plan(tmp_path, "tau", for_tag="tau/v2.0.0")

    (tmp_path / "py").mkdir()
    (tmp_path / "py" / "uv.lock").write_text('version = 1\n[[package]]\nname = "tau"\n', "utf-8")
    sdist = tmp_path / "tau-1.0.0.tar.gz"
    sdist.write_bytes(b"tar")
    monkeypatch.setattr(release, "load_pyproject_scripts", _scripts)
    monkeypatch.setattr(release, "load_template", _tmpl)
    rendered = release.formula(tmp_path, "tau", tag="tau/v1.0.0", sdist=str(sdist))
    assert "tau-1.0.0.tar.gz" in rendered

    monkeypatch.setattr(release, "build_python_release", _build)
    f_path, n_path = release.build(
        tmp_path, tag="tau/v1.0.0", out_dir=tmp_path / "dist", notes_out=tmp_path / "n.md"
    )
    assert f_path == tmp_path / "dist" / "tau/v1.0.0.rb"
    assert n_path == tmp_path / "n.md"


def test_mail_watch_polls_until_timeout(tmp_path: Path) -> None:
    res = mail.watch("alice", timeout_s=0.02, root=tmp_path, poll_s=0.005)
    assert res.mail_waiting is False
