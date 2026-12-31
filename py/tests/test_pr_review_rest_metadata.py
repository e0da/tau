"""Least-privilege REST PR metadata reader regressions (#834)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from tau import composition
from tau.adapters import gh_app
from tau.adapters.gh_pr import SubprocessGh
from tau.app.pr import review as pr_review
from tau.domain.attack_lenses import (
    AttackLensId,
    FalsificationEvidence,
    FalsificationHypothesis,
    select_attack_lenses,
)
from tau.domain.verdict_record import (
    VERDICT_RECORD_VERSION,
    Axis12Check,
    ModelEvidenceChecklist,
    VerdictRecord,
    pr_body_digest,
    render_verdict_record_block,
)
from tau.entrypoints.cli import main as cli_main

PRIVATE_REPO = "example/private-repo"
HEAD_SHA = "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2"
REVIEW_TOKEN = "ghs_least_privilege_review_token_only"  # noqa: S105
PR_BODY = (
    "As an **operator**, I can **approve private-repo PRs with least-privilege tokens**, "
    "so that **review Apps never require contents:read**.\n\n"
    "## Summary\nRead PR metadata via REST.\n\n"
    "## Verification\n"
    "- **Observed failure (Red):** `gh pr view` fails without `contents:read`.\n"
    "- **Passing checks (Green):** REST endpoints succeed with `pull_requests:write`.\n\n"
    "## Defenses\n- Defense: none added\n\n"
    "## Principles Cited\n- Explicit authority (#834).\n"
)

# 100 benign page-1 docs + 3 page-2 files including Tier-2 security/adapter paths.
PAGE_1_FILES: tuple[str, ...] = tuple(f"docs/notes/page1-{i:03d}.md" for i in range(100))
PAGE_2_FILES: tuple[str, ...] = (
    "py/tau/adapters/broker_client.py",
    "py/tau/entrypoints/cli.py",
    "ex/lib/tau/domain/vault.ex",
)
ALL_PR_FILES: tuple[str, ...] = PAGE_1_FILES + PAGE_2_FILES


def _verdict_body(
    *,
    lenses: tuple[AttackLensId, ...],
    pr_number: int = 42,
    head_sha: str = HEAD_SHA,
    pr_body: str = PR_BODY,
) -> str:
    hypotheses = tuple(
        FalsificationHypothesis(
            lens_id=lid,
            hypothesis=f"Attempted to bypass invariant for {lid}",
            why_resisted=f"Verified fail-closed behavior under {lid}",
        )
        for lid in lenses
    )
    record = VerdictRecord(
        schema_version=VERDICT_RECORD_VERSION,
        pr_number=pr_number,
        head_sha=head_sha,
        reviewer="review-app[bot]",
        reviewer_harness="gemini",
        verdict="APPROVE",
        pr_body_sha256=pr_body_digest(pr_body),
        axis_1_2=Axis12Check(
            checked=True,
            summary="Verified REST metadata wiring and least-privilege token isolation.",
        ),
        model_evidence_checklist=ModelEvidenceChecklist(True, True, True),
        axis_3_falsification=FalsificationEvidence(
            verdict="pass",
            hypotheses=hypotheses,
            breaks=(),
        ),
        unresolved_blockers=0,
    )
    header = f"Reviewer: {record.reviewer}\n\nCold Red-Team Review"
    return f"{header}\n\n{render_verdict_record_block(record)}"


def _install_fake_gh(
    tmp_path: Path,
    *,
    expected_token: str = REVIEW_TOKEN,
    pr_number: int = 42,
    pr_body: str = PR_BODY,
    files: tuple[str, ...] = ALL_PR_FILES,
    fail_rest_status: int | None = None,
) -> tuple[Path, Path]:
    """Install a least-privilege fake `gh` binary that rejects GraphQL / `gh pr view`."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    log_path = tmp_path / "gh_calls.jsonl"
    config_path = tmp_path / "fake_gh_config.json"
    config_path.write_text(
        json.dumps(
            {
                "expected_token": expected_token,
                "repo": PRIVATE_REPO,
                "pr_number": pr_number,
                "head_sha": HEAD_SHA,
                "pr_body": pr_body,
                "files": list(files),
                "fail_rest_status": fail_rest_status,
                "log_path": str(log_path),
            }
        ),
        encoding="utf-8",
    )

    gh_script = bin_dir / "gh"
    gh_script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        f"cfg = json.loads(open({str(config_path)!r}, encoding='utf-8').read())\n"
        "argv = sys.argv[1:]\n"
        "token = os.environ.get('GH_TOKEN', '')\n"
        "with open(cfg['log_path'], 'a', encoding='utf-8') as fp:\n"
        "    fp.write(json.dumps({'argv': argv, 'gh_token': token}) + '\\n')\n"
        "if token != cfg['expected_token']:\n"
        "    sys.stderr.write('gh: ambient auth rejected; expected review token\\n')\n"
        "    sys.exit(1)\n"
        "if argv[:2] == ['pr', 'view']:\n"
        "    sys.stderr.write('gh: Resource not accessible by integration (contents:read)\\n')\n"
        "    sys.exit(1)\n"
        "if argv[:2] == ['api', 'graphql']:\n"
        "    sys.stderr.write('gh: GraphQL forbidden for least-privilege review token\\n')\n"
        "    sys.exit(1)\n"
        "pr_path = f\"repos/{cfg['repo']}/pulls/{cfg['pr_number']}\"\n"
        "files_path = f\"repos/{cfg['repo']}/pulls/{cfg['pr_number']}/files?per_page=100\"\n"
        "checks_path = f\"repos/{cfg['repo']}/check-runs\"\n"
        "reviews_path = f\"repos/{cfg['repo']}/pulls/{cfg['pr_number']}/reviews\"\n"
        "if argv == ['api', pr_path]:\n"
        "    if cfg['fail_rest_status']:\n"
        "        sys.stderr.write(f\"gh: HTTP {cfg['fail_rest_status']} Forbidden\\n\")\n"
        "        sys.exit(1)\n"
        "    payload = {\n"
        "        'number': cfg['pr_number'],\n"
        "        'state': 'open',\n"
        "        'draft': False,\n"
        "        'body': cfg['pr_body'],\n"
        "        'user': {'login': 'builder-app[bot]'},\n"
        "        'head': {'sha': cfg['head_sha']},\n"
        "    }\n"
        "    sys.stdout.write(json.dumps(payload))\n"
        "    sys.exit(0)\n"
        "if argv == ['api', '--paginate', files_path, '--jq', '.[] | tojson']:\n"
        "    if cfg['fail_rest_status']:\n"
        "        sys.stderr.write(f\"gh: HTTP {cfg['fail_rest_status']} Forbidden\\n\")\n"
        "        sys.exit(1)\n"
        "    for name in cfg['files']:\n"
        "        sys.stdout.write(json.dumps({'filename': name}) + '\\n')\n"
        "    sys.exit(0)\n"
        "if len(argv) >= 4 and argv[:3] == ['api', '-X', 'POST'] and argv[3] == checks_path:\n"
        "    sys.stdout.write(json.dumps({'id': 1, 'status': 'completed'}))\n"
        "    sys.exit(0)\n"
        "if len(argv) >= 4 and argv[:3] == ['api', '-X', 'POST'] and argv[3] == reviews_path:\n"
        "    sys.stdout.write(json.dumps({'id': 2, 'state': 'APPROVED'}))\n"
        "    sys.exit(0)\n"
        "sys.stderr.write(f'unexpected gh invocation: {argv!r}\\n')\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    gh_script.chmod(gh_script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return bin_dir, log_path


def _read_gh_log(log_path: Path) -> list[dict[str, object]]:
    if not log_path.exists():
        return []
    return [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_subprocess_gh_view_pr_metadata_enforces_token_and_paginates_rest() -> None:
    """Strict credential isolation and REST pagination on `SubprocessGh.view_pr_metadata`."""
    calls: list[list[str]] = []

    def _forbid_run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        del kwargs
        calls.append(argv)
        raise AssertionError("subprocess.run must not be called when require_token=True is unset")

    gh_no_tok = SubprocessGh(
        run=_forbid_run,
        repo=PRIVATE_REPO,
        token_provider=lambda: None,
        require_token=True,
    )
    with pytest.raises(RuntimeError, match="refusing to fall back to ambient gh credentials"):
        gh_no_tok.view_pr_metadata(42)
    assert calls == []

    seen_envs: list[dict[str, str]] = []

    def _rest_run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        env = kwargs.get("env")
        assert isinstance(env, dict)
        seen_envs.append(cast(dict[str, str], env))
        if argv == ["gh", "api", f"repos/{PRIVATE_REPO}/pulls/42"]:
            return subprocess.CompletedProcess(
                argv,
                0,
                stdout=json.dumps(
                    {
                        "state": "open",
                        "draft": True,
                        "body": PR_BODY,
                        "title": "fix(review): verify the exact packet",
                        "changed_files": len(ALL_PR_FILES),
                        "user": {"login": "builder-app[bot]"},
                        "head": {"sha": HEAD_SHA},
                    }
                ),
                stderr="",
            )
        if argv == [
            "gh",
            "api",
            "--paginate",
            f"repos/{PRIVATE_REPO}/pulls/42/files?per_page=100",
            "--jq",
            ".[] | tojson",
        ]:
            stdout = "\n".join(json.dumps({"filename": p}) for p in ALL_PR_FILES) + "\n"
            return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")
        raise AssertionError(f"unexpected gh argv: {argv!r}")

    gh_ok = SubprocessGh(
        run=_rest_run,
        repo=PRIVATE_REPO,
        token_provider=lambda: REVIEW_TOKEN,
        require_token=True,
    )
    pr = gh_ok.view_pr_metadata(42)
    assert pr.author_login == "builder-app[bot]"
    assert pr.body == PR_BODY
    assert pr.title == "fix(review): verify the exact packet"
    assert pr.changed_file_count == len(ALL_PR_FILES)
    assert pr.head_ref_oid == HEAD_SHA
    assert pr.is_draft is True
    assert pr.state == "OPEN"
    assert len(pr.files) == len(ALL_PR_FILES)
    assert pr.files[-1] == {"path": PAGE_2_FILES[-1]}
    assert all(env.get("GH_TOKEN") == REVIEW_TOKEN for env in seen_envs)

    # Malformed non-dict PR or file responses fail closed with RuntimeError.
    def _bad_pr_run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 0, stdout="[]", stderr="")

    gh_bad_pr = SubprocessGh(
        run=_bad_pr_run,
        repo=PRIVATE_REPO,
        token_provider=lambda: REVIEW_TOKEN,
        require_token=True,
    )
    with pytest.raises(RuntimeError, match="non-object"):
        gh_bad_pr.view_pr_metadata(42)

    def _bad_files_run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        if argv == ["gh", "api", f"repos/{PRIVATE_REPO}/pulls/42"]:
            return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout='{"filename": ""}\n', stderr="")

    gh_bad_file = SubprocessGh(
        run=_bad_files_run,
        repo=PRIVATE_REPO,
        token_provider=lambda: REVIEW_TOKEN,
        require_token=True,
    )
    with pytest.raises(RuntimeError, match="without filename"):
        gh_bad_file.view_pr_metadata(42)


def _forbid_pr_forge(**_: object) -> object:
    pytest.fail("pr review create must never call composition.pr_forge")


def _review_create_argv(body: str) -> list[str]:
    return [
        "pr",
        "review",
        "create",
        "--repo",
        PRIVATE_REPO,
        "--pr",
        "42",
        "--commit-id",
        HEAD_SHA,
        "--event",
        "APPROVE",
        "--check-run",
        "--body",
        body,
    ]


def test_cli_pr_review_create_uses_least_privilege_rest_and_paginates_page2_lenses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Positive: `cli_main` + `composition.pr_review_ports` succeeds with REST + >100 files."""
    bin_dir, log_path = _install_fake_gh(tmp_path)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("GH_TOKEN", "ambient-personal-token-must-never-be-used")
    monkeypatch.setattr(composition, "pr_authority_mode", lambda: "three_principal")

    def _fixed_token(_repo: str | None) -> str:
        return REVIEW_TOKEN

    monkeypatch.setattr(composition, "pr_forge", _forbid_pr_forge)
    monkeypatch.setattr(gh_app, "review_token", _fixed_token)

    real_model = composition.system_model().load_model()
    page1_sel = select_attack_lenses(PAGE_1_FILES, model=real_model)
    full_sel = select_attack_lenses(ALL_PR_FILES, model=real_model)
    assert full_sel.requires_red_team is True
    assert set(full_sel.lens_ids) - set(page1_sel.lens_ids)

    valid_body = _verdict_body(lenses=full_sel.lens_ids)
    with pytest.raises(SystemExit) as ok_exc:
        cli_main(_review_create_argv(valid_body))
    assert ok_exc.value.code == 0, capsys.readouterr().err
    calls = _read_gh_log(log_path)
    assert len(calls) == 4
    assert all(c["gh_token"] == REVIEW_TOKEN for c in calls)
    assert calls[0]["argv"] == ["api", f"repos/{PRIVATE_REPO}/pulls/42"]
    assert calls[1]["argv"] == [
        "api",
        "--paginate",
        f"repos/{PRIVATE_REPO}/pulls/42/files?per_page=100",
        "--jq",
        ".[] | tojson",
    ]
    assert isinstance(calls[2]["argv"], list)
    assert calls[2]["argv"][:4] == ["api", "-X", "POST", f"repos/{PRIVATE_REPO}/pulls/42/reviews"]
    assert "event=COMMENT" in calls[2]["argv"]
    assert isinstance(calls[3]["argv"], list)
    assert calls[3]["argv"][:4] == ["api", "-X", "POST", f"repos/{PRIVATE_REPO}/check-runs"]


def test_cli_pr_review_create_fail_closed_controls_against_rest_metadata(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Negative: empty Axis 3, stale body, missing token (exit 6), and REST 403 fail closed."""
    bin_dir, log_path = _install_fake_gh(tmp_path)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("GH_TOKEN", "ambient-personal-token-must-never-be-used")
    monkeypatch.setattr(composition, "pr_authority_mode", lambda: "three_principal")
    active_token: list[str | None] = [REVIEW_TOKEN]

    def _dynamic_token(_repo: str | None) -> str | None:
        return active_token[0]

    monkeypatch.setattr(composition, "pr_forge", _forbid_pr_forge)
    monkeypatch.setattr(gh_app, "review_token", _dynamic_token)
    real_model = composition.system_model().load_model()
    full_sel = select_attack_lenses(ALL_PR_FILES, model=real_model)
    valid_body = _verdict_body(lenses=full_sel.lens_ids)

    # 1. Empty Axis 3 lenses (ignoring page-2 Tier-2 files) rejected before posting.
    with pytest.raises(SystemExit) as empty_exc:
        cli_main(_review_create_argv(_verdict_body(lenses=())))
    assert empty_exc.value.code == 1
    assert "missing falsification hypotheses" in capsys.readouterr().err
    assert len(_read_gh_log(log_path)) == 2

    # 2. Stale pr_body_sha256 against REST-fetched PR body rejected before posting.
    log_path.unlink()
    with pytest.raises(SystemExit) as stale_exc:
        cli_main(_review_create_argv(_verdict_body(lenses=full_sel.lens_ids, pr_body="stale body")))
    assert stale_exc.value.code == 1
    assert "PR body/evidence changed since review" in capsys.readouterr().err
    assert len(_read_gh_log(log_path)) == 2

    # 3. Missing review_token exits AUTH_REQUIRED_EXIT (6) with zero `gh` calls.
    log_path.unlink()
    active_token[0] = None
    with pytest.raises(SystemExit) as no_tok_exc:
        cli_main(_review_create_argv(valid_body))
    assert no_tok_exc.value.code == pr_review.AUTH_REQUIRED_EXIT
    assert _read_gh_log(log_path) == []
    capsys.readouterr()

    # 4. REST HTTP 403 fails closed with exit 1 and posts neither check run nor review.
    active_token[0] = REVIEW_TOKEN
    _install_fake_gh(tmp_path, fail_rest_status=403)
    with pytest.raises(SystemExit) as err_403_exc:
        cli_main(_review_create_argv(valid_body))
    assert err_403_exc.value.code == 1
    assert "failed to fetch PR metadata" in capsys.readouterr().err
    logged = _read_gh_log(log_path)
    assert len(logged) == 1
    assert logged[0]["argv"] == ["api", f"repos/{PRIVATE_REPO}/pulls/42"]
