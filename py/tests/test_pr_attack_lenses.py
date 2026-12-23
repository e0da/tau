"""Unit and CLI tests for `tau pr check --attack-lenses` (#668 Peel 2)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tau.app import pr as pr_app
from tau.contracts.pr import PullRequest, Review
from tau.contracts.system_model import (
    ExtractedFact,
    ProcessSpec,
    StoreSpec,
    SystemModel,
    TrustBoundarySpec,
)
from tau.entrypoints.cli import main as cli_main


class _FakeForge:
    def __init__(
        self,
        pr: PullRequest | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self._pr = pr
        self._error = error
        self.viewed: list[int] = []

    def view_pr(self, pr_number: int) -> PullRequest:
        self.viewed.append(pr_number)
        if self._error is not None:
            raise self._error
        assert self._pr is not None
        return self._pr

    def stack_prs(self, pr_number: int) -> list[int]:
        return [pr_number]

    def reviews(self, pr_number: int) -> list[Review]:
        return []

    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
        return 0

    def mark_ready(self, pr_number: int) -> int:
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        return 0


class _FakeSystemModelPort:
    def __init__(
        self,
        model: SystemModel | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self._model = model or _sample_model()
        self._error = error

    def load_model(self, repo_root: Path | None = None) -> SystemModel:
        if self._error is not None:
            raise self._error
        return self._model

    def extract_facts(
        self,
        model: SystemModel,
        repo_root: Path | None = None,
    ) -> tuple[ExtractedFact, ...]:
        return ()


def _sample_model() -> SystemModel:
    return SystemModel(
        processes={
            "process.api_server": ProcessSpec(
                id="process.api_server",
                workspace="py",
                kind="service",
                bound_to=("py/tau/adapters/api_server.py",),
            ),
        },
        stores={
            "store.ledger": StoreSpec(
                id="store.ledger",
                role="owner",
                scope="fleet",
                hosted_by="backing.postgres",
                owner_process="process.api_server",
                bound_to=("py/tau/adapters/ledger_store.py",),
                intent_owner="maintainer",
            ),
        },
        trust_boundaries={
            "boundary.primary": TrustBoundarySpec(
                id="boundary.primary",
                description="Primary authority boundary.",
                allowed_harnesses=("claude", "codex", "antigravity"),
                authority_profile="three_principal",
            ),
            "boundary.external_advisory": TrustBoundarySpec(
                id="boundary.external_advisory",
                description="External advisory boundary.",
                allowed_harnesses=("claude", "codex"),
                authority_profile="advisory",
            ),
        },
    )


def test_pr_check_attack_lenses_tier_0_docs_only(capsys: pytest.CaptureFixture[str]) -> None:
    rc = pr_app.check(
        attack_lenses=True,
        paths=("docs/README.md",),
        system_model=_FakeSystemModelPort(),
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "Attack Lens Brief:" in out
    assert "review_tier: tier_0" in out
    assert "required_lenses: none" in out
    assert "matched_subjects: none" in out


def test_pr_check_attack_lenses_tier_1_low_risk_path(capsys: pytest.CaptureFixture[str]) -> None:
    rc = pr_app.check(
        attack_lenses=True,
        paths=("py/tests/test_helper.py",),
        as_json=True,
        system_model=_FakeSystemModelPort(),
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["pr_number"] is None
    assert payload["tier"] == "tier_1"
    assert payload["requires_red_team"] is False
    assert payload["touched_paths"] == ["py/tests/test_helper.py"]
    assert payload["unmodeled_paths"] == ["py/tests/test_helper.py"]
    assert payload["lens_ids"] == ["silent_fallback_tautology"]
    assert payload["cross_model_review"] is None


def test_pr_check_attack_lenses_tier_2_via_fake_forge_and_cross_model(
    capsys: pytest.CaptureFixture[str],
) -> None:
    pr = PullRequest(
        files=(
            {"path": "py/tau/adapters/api_server.py"},
            {"path": "py/tau/adapters/ledger_store.py"},
        ),
    )
    forge = _FakeForge(pr)
    rc = pr_app.check(
        42,
        attack_lenses=True,
        author_harness="claude",
        gh=forge,
        system_model=_FakeSystemModelPort(),
    )
    assert rc == 0
    assert forge.viewed == [42]
    out = capsys.readouterr().out
    assert "Attack Lens Brief (PR #42):" in out
    assert "review_tier: tier_2" in out
    assert "process.api_server" in out
    assert "store.ledger" in out
    assert "cross_model_reviewers (boundary.primary, author=claude): codex, antigravity" in out
    assert "Lenses:" in out


def test_pr_check_attack_lenses_json_with_explicit_boundary(
    capsys: pytest.CaptureFixture[str],
) -> None:
    pr = PullRequest(files=({"path": "py/tau/adapters/api_server.py"},))
    rc = pr_app.check(
        77,
        attack_lenses=True,
        as_json=True,
        author_harness="claude",
        boundary="boundary.external_advisory",
        gh=_FakeForge(pr),
        system_model=_FakeSystemModelPort(),
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["pr_number"] == 77
    assert payload["tier"] == "tier_2"
    assert payload["requires_red_team"] is True
    assert "process.api_server" in payload["matched_subjects"]
    assert "hostile_input" in payload["lens_ids"]
    assert payload["cross_model_review"] == {
        "author_harness": "claude",
        "boundary": "boundary.external_advisory",
        "allowed_reviewers": ["codex"],
    }


def test_pr_check_attack_lenses_runtime_errors(capsys: pytest.CaptureFixture[str]) -> None:
    # Forge failure
    rc_forge = pr_app.check(
        99,
        attack_lenses=True,
        gh=_FakeForge(error=RuntimeError("gh unavailable")),
        system_model=_FakeSystemModelPort(),
    )
    assert rc_forge == 1
    assert "failed to inspect PR files for attack lenses" in capsys.readouterr().err

    # SystemModel load failure
    rc_model = pr_app.check(
        attack_lenses=True,
        paths=("docs/README.md",),
        system_model=_FakeSystemModelPort(error=RuntimeError("cue export failed")),
    )
    assert rc_model == 1
    assert "failed to load system model" in capsys.readouterr().err

    # Unknown trust boundary
    rc_boundary = pr_app.check(
        attack_lenses=True,
        paths=("docs/README.md",),
        author_harness="claude",
        boundary="boundary.missing",
        system_model=_FakeSystemModelPort(),
    )
    assert rc_boundary == 1
    err = capsys.readouterr().err
    assert "unknown trust boundary" in err
    assert "boundary.primary" in err

    # Empty author harness
    rc_harness = pr_app.check(
        attack_lenses=True,
        paths=("docs/README.md",),
        author_harness="   ",
        system_model=_FakeSystemModelPort(),
    )
    assert rc_harness == 1
    assert "author_harness must be non-empty" in capsys.readouterr().err


def test_pr_check_attack_lenses_value_errors() -> None:
    port = _FakeSystemModelPort()
    with pytest.raises(ValueError, match="not both"):
        pr_app.check(12, attack_lenses=True, paths=("docs/README.md",), system_model=port)
    with pytest.raises(ValueError, match="either pr_number or paths"):
        pr_app.check(attack_lenses=True, system_model=port)
    with pytest.raises(ValueError, match="author_harness"):
        pr_app.check(
            attack_lenses=True,
            paths=("docs/README.md",),
            boundary="boundary.primary",
            system_model=port,
        )
    with pytest.raises(ValueError, match="system_model"):
        pr_app.check(attack_lenses=True, paths=("docs/README.md",))


def test_cli_pr_check_attack_lenses_usage_errors(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as missing:
        cli_main(["pr", "check", "--attack-lenses"])
    assert missing.value.code == 2
    assert "either PR_NUMBER or --paths" in capsys.readouterr().err

    with pytest.raises(SystemExit) as both:
        cli_main(["pr", "check", "42", "--attack-lenses", "--paths", "docs/README.md"])
    assert both.value.code == 2
    assert "not both" in capsys.readouterr().err

    with pytest.raises(SystemExit) as boundary_only:
        cli_main(
            [
                "pr",
                "check",
                "--attack-lenses",
                "--paths",
                "docs/README.md",
                "--boundary",
                "boundary.primary",
            ]
        )
    assert boundary_only.value.code == 2
    assert "--author-harness is required" in capsys.readouterr().err


def test_cli_pr_check_attack_lenses_wires_action_and_real_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, object]] = []

    def _fake_pr_check(pr_number: int | None = None, **kwargs: object) -> int:
        calls.append({"pr_number": pr_number, **kwargs})
        return 0

    monkeypatch.setattr("tau.composition.actions.pr_check", _fake_pr_check)
    with pytest.raises(SystemExit) as ok_exit:
        cli_main(
            [
                "pr",
                "check",
                "--attack-lenses",
                "--paths",
                "py/tau/adapters/gh_pr.py",
                "py/tau/entrypoints/cli.py",
                "--author-harness",
                "codex",
                "--boundary",
                "boundary.primary",
                "--json",
            ]
        )
    assert ok_exit.value.code == 0
    assert len(calls) == 1
    assert calls[0]["pr_number"] is None
    assert calls[0]["attack_lenses"] is True
    assert calls[0]["paths"] == ("py/tau/adapters/gh_pr.py", "py/tau/entrypoints/cli.py")
    assert calls[0]["as_json"] is True
    assert calls[0]["author_harness"] == "codex"
    assert calls[0]["boundary"] == "boundary.primary"
    assert calls[0]["system_model"] is not None


def test_cli_pr_check_attack_lenses_end_to_end_real_system_model(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as ok_exit:
        cli_main(
            [
                "pr",
                "check",
                "--attack-lenses",
                "--paths",
                "py/tau/adapters/gh_pr.py",
                "--author-harness",
                "claude",
                "--json",
            ]
        )
    assert ok_exit.value.code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["tier"] == "tier_2"
    assert payload["requires_red_team"] is True
    assert "hostile_input" in payload["lens_ids"]
    assert payload["cross_model_review"] == {
        "author_harness": "claude",
        "boundary": "boundary.primary",
        "allowed_reviewers": ["codex", "antigravity"],
    }


def test_pr_check_attack_lenses_empty_boundary_and_empty_pr_files(
    capsys: pytest.CaptureFixture[str],
) -> None:
    rc_empty_boundary = pr_app.check(
        attack_lenses=True,
        paths=("docs/README.md",),
        author_harness="claude",
        boundary="",
        system_model=_FakeSystemModelPort(),
    )
    assert rc_empty_boundary == 1
    assert "unknown trust boundary ''" in capsys.readouterr().err

    rc_empty_files = pr_app.check(
        55,
        attack_lenses=True,
        as_json=True,
        gh=_FakeForge(PullRequest(files=())),
        system_model=_FakeSystemModelPort(),
    )
    assert rc_empty_files == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["pr_number"] == 55
    assert payload["tier"] == "tier_0"
    assert payload["touched_paths"] == []
    assert payload["lens_ids"] == []


def test_pr_check_rejects_conflicting_modes_and_stray_attack_lens_options(
    capsys: pytest.CaptureFixture[str],
) -> None:
    port = _FakeSystemModelPort()
    with pytest.raises(ValueError, match="at most one check mode"):
        pr_app.check(
            42,
            ready_guard=True,
            attack_lenses=True,
            system_model=port,
        )
    with pytest.raises(ValueError, match="require attack_lenses=True"):
        pr_app.check(42, paths=("docs/README.md",))
    with pytest.raises(ValueError, match="require attack_lenses=True"):
        pr_app.check(42, as_json=True)
    with pytest.raises(ValueError, match="require attack_lenses=True"):
        pr_app.check(42, author_harness="claude")
    with pytest.raises(ValueError, match="require attack_lenses=True"):
        pr_app.check(42, boundary="boundary.primary")

    with pytest.raises(SystemExit) as conflict:
        cli_main(["pr", "check", "42", "--attack-lenses", "--ready-guard"])
    assert conflict.value.code == 2
    assert "at most one mode flag" in capsys.readouterr().err

    with pytest.raises(SystemExit) as stray_paths:
        cli_main(["pr", "check", "42", "--paths", "docs/README.md"])
    assert stray_paths.value.code == 2
    assert "require --attack-lenses" in capsys.readouterr().err

    with pytest.raises(SystemExit) as stray_json:
        cli_main(["pr", "check", "42", "--json"])
    assert stray_json.value.code == 2
    assert "require --attack-lenses" in capsys.readouterr().err


def test_pr_check_attack_lenses_requirement_provenance_text_and_json(
    capsys: pytest.CaptureFixture[str],
) -> None:
    paths = ("schemas/channels.cue", "py/tau/domain/validation.py")

    rc_text = pr_app.check(
        attack_lenses=True,
        paths=paths,
        as_json=False,
        system_model=_FakeSystemModelPort(),
    )
    assert rc_text == 0
    out_text = capsys.readouterr().out
    assert "requirement_provenance (WIP-as-Truth & Requirement Provenance)" in out_text
    assert "authoritative requirement or recorded decision" in out_text

    rc_json = pr_app.check(
        attack_lenses=True,
        paths=paths,
        as_json=True,
        system_model=_FakeSystemModelPort(),
    )
    assert rc_json == 0
    payload = json.loads(capsys.readouterr().out)
    assert "requirement_provenance" in payload["lens_ids"]
    provenance_entries = [
        item for item in payload["selected_lenses"] if item["id"] == "requirement_provenance"
    ]
    assert len(provenance_entries) == 1
    assert provenance_entries[0]["name"] == "WIP-as-Truth & Requirement Provenance"
    assert len(provenance_entries[0]["triggers"]) == 2
