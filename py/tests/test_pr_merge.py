"""Unit tests for tau.adapters.gh_pr merge and ready gates (with D-095 signed receipts)."""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from tau.adapters.config import config
from tau.adapters.gh_pr import verify_signed_receipt
from tau.adapters.ssh_sign import format_author_receipt, format_review_receipt
from tau.domain.pr_gate import evaluate_pr_merge_payload as _eval_domain


def evaluate_pr_merge_payload(payload: dict[str, object]) -> list[str]:
    return _eval_domain(payload, verify_receipt=verify_signed_receipt)


SHA = "a" * 40
SHA_OTHER = "b" * 40
_KEYS: dict[str, Path] = {}


def _gen_key(root: Path, principal: str) -> tuple[Path, str]:
    key = root / f"{principal}_ed25519"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
        check=True,
    )
    pub = (root / f"{principal}_ed25519.pub").read_text(encoding="utf-8").strip()
    return key, f"{principal} {pub}"


@pytest.fixture(scope="module", autouse=True)
def _throwaway_signers() -> Iterator[None]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        claude_key, claude_line = _gen_key(root, "claude")
        gemini_key, gemini_line = _gen_key(root, "gemini")
        rogue_key, _ = _gen_key(root, "rogue")
        signers = root / "allowed_signers"
        signers.write_text(f"{claude_line}\n{gemini_line}\n", encoding="utf-8")
        _KEYS["claude"] = claude_key
        _KEYS["gemini"] = gemini_key
        _KEYS["rogue"] = rogue_key
        _KEYS["_root"] = root
        with config.scope({"pr": {"allowed_signers": str(signers)}}):
            yield
        _KEYS.clear()


def _receipt(
    sha: str = SHA, reviewer: str = "gemini", verdict: str = "PASS", *, signed: bool = True
) -> str:
    if not signed:
        return (
            f"## Review Receipt\n- Reviewed SHA: `{sha}`\n"
            f"- Reviewer: {reviewer}\n- Verdict: {verdict}"
        )
    return format_review_receipt(
        reviewer=reviewer,
        head_sha=sha,
        verdict=verdict,
        at="2026-12-08T01:00:00Z",
        key_path=_KEYS[reviewer],
    )


def _author_receipt(sha: str = SHA, author: str = "claude") -> str:
    return format_author_receipt(author=author, head_sha=sha, key_path=_KEYS[author])


def _passing(title: str = "docs(repo): x") -> dict[str, object]:
    return {
        "title": title,
        "mergeable": "MERGEABLE",
        "body": "## Summary\nReal PR body\n\n## Verification & Red-Green Receipt\n- green",
        "headRefOid": SHA,
        "statusCheckRollup": [
            {"name": "Repo Checks", "status": "COMPLETED", "conclusion": "SUCCESS"},
            {"name": "CodeQL", "status": "COMPLETED", "conclusion": "SUCCESS"},
        ],
        "comments": [
            {"createdAt": "2026-12-08T00:59:00Z", "body": _author_receipt()},
            {"createdAt": "2026-12-08T01:00:00Z", "body": _receipt()},
        ],
    }


def test_evaluate_pr_merge_payload_rejects_empty_or_null_body_and_missing_head() -> None:
    for body in ("   ", None):
        errors = evaluate_pr_merge_payload(
            {"body": body, "mergeable": "MERGEABLE", "headRefOid": SHA, "comments": []}
        )
        assert any("PR body is empty" in e for e in errors)
        assert any("no independent Review Receipt" in e for e in errors)

    no_head = evaluate_pr_merge_payload(
        {
            "title": "docs(repo): x",
            "mergeable": "MERGEABLE",
            "body": "## Summary\nValid\n\n## Receipts\n- green",
            "headRefOid": "",
            "comments": [{"body": _receipt()}],
        }
    )
    assert len(no_head) == 1 and "missing headRefOid" in no_head[0]


def test_evaluate_pr_merge_payload_rejects_stale_and_revoked_receipt() -> None:
    stale = _passing()
    stale["comments"] = [
        {"createdAt": "2026-12-07T00:59:00Z", "body": _author_receipt()},
        {"createdAt": "2026-12-07T01:00:00Z", "body": _receipt(sha="0" * 40)},
    ]
    errors_stale = evaluate_pr_merge_payload(stale)
    assert len(errors_stale) == 1 and "stale" in errors_stale[0]

    revoked = _passing()
    revoked["comments"] = [
        {"createdAt": "2026-12-07T00:59:00Z", "body": _author_receipt()},
        {"createdAt": "2026-12-07T01:00:00Z", "body": _receipt(verdict="PASS")},
        {"createdAt": "2026-12-07T02:00:00Z", "body": _receipt(verdict="FAIL")},
    ]
    errors_revoked = evaluate_pr_merge_payload(revoked)
    assert len(errors_revoked) == 1


def test_evaluate_pr_merge_payload_rejects_unsigned_self_signed_and_wrong_sha_sig() -> None:
    """D-095 seeded-bug checks: unsigned, author-signed, wrong-SHA-signed, missing author fail."""
    unsigned = _passing()
    unsigned["comments"] = [
        {"createdAt": "2026-12-08T00:59:00Z", "body": _author_receipt()},
        {"createdAt": "2026-12-08T01:00:00Z", "body": _receipt(signed=False)},
    ]
    assert evaluate_pr_merge_payload(unsigned) != []

    self_signed = _passing()
    self_signed["comments"] = [
        {"createdAt": "2026-12-08T00:59:00Z", "body": _author_receipt(author="claude")},
        {"createdAt": "2026-12-08T01:00:00Z", "body": _receipt(reviewer="claude")},
    ]
    assert evaluate_pr_merge_payload(self_signed) != []

    wrong_sha_body = _receipt(sha=SHA_OTHER).replace(
        f"- Reviewed SHA: `{SHA_OTHER}`", f"- Reviewed SHA: `{SHA}`"
    )
    wrong_sha = _passing()
    wrong_sha["comments"] = [
        {"createdAt": "2026-12-08T00:59:00Z", "body": _author_receipt()},
        {"createdAt": "2026-12-08T01:00:00Z", "body": wrong_sha_body},
    ]
    assert evaluate_pr_merge_payload(wrong_sha) != []

    no_author = _passing()
    no_author["comments"] = [{"createdAt": "2026-12-08T01:00:00Z", "body": _receipt()}]
    assert evaluate_pr_merge_payload(no_author) != []

    wrong_key = _passing()
    wrong_key["comments"] = [
        {"createdAt": "2026-12-08T00:59:00Z", "body": _author_receipt()},
        {
            "createdAt": "2026-12-08T01:00:00Z",
            "body": format_review_receipt(
                reviewer="gemini",
                head_sha=SHA,
                verdict="PASS",
                at="2026-12-08T01:00:00Z",
                key_path=_KEYS["rogue"],
            ),
        },
    ]
    assert evaluate_pr_merge_payload(wrong_key) != []

    wrong_author_sha = _passing()
    wrong_author_sha["comments"] = [
        {"createdAt": "2026-12-08T00:59:00Z", "body": _author_receipt(sha=SHA_OTHER)},
        {"createdAt": "2026-12-08T01:00:00Z", "body": _receipt()},
    ]
    assert evaluate_pr_merge_payload(wrong_author_sha) != []


def test_shared_key_under_two_principals_and_wildcard_principal_rejected() -> None:
    """PR 91 finding #2: independence compares public keys and refuses wildcard principals."""
    root = _KEYS["_root"]
    claude_pub = (root / "claude_ed25519.pub").read_text(encoding="utf-8").strip()
    shared_signers = root / "shared_signers"
    shared_signers.write_text(f"claude {claude_pub}\ngemini {claude_pub}\n", encoding="utf-8")
    payload = _passing()
    payload["comments"] = [
        {"createdAt": "2026-12-08T00:59:00Z", "body": _author_receipt(author="claude")},
        {
            "createdAt": "2026-12-08T01:00:00Z",
            "body": format_review_receipt(
                reviewer="gemini",
                head_sha=SHA,
                verdict="PASS",
                at="2026-12-08T01:00:00Z",
                key_path=_KEYS["claude"],
            ),
        },
    ]
    with config.scope({"pr": {"allowed_signers": str(shared_signers)}}):
        assert evaluate_pr_merge_payload(payload) != []

    rogue_pub = (root / "rogue_ed25519.pub").read_text(encoding="utf-8").strip()
    wildcard_signers = root / "wildcard_signers"
    wildcard_signers.write_text(f"claude {claude_pub}\n* {rogue_pub}\n", encoding="utf-8")
    wildcard_payload = _passing()
    wildcard_payload["comments"] = [
        {"createdAt": "2026-12-08T00:59:00Z", "body": _author_receipt(author="claude")},
        {
            "createdAt": "2026-12-08T01:00:00Z",
            "body": format_review_receipt(
                reviewer="gemini",
                head_sha=SHA,
                verdict="PASS",
                at="2026-12-08T01:00:00Z",
                key_path=_KEYS["rogue"],
            ),
        },
    ]
    with config.scope({"pr": {"allowed_signers": str(wildcard_signers)}}):
        assert evaluate_pr_merge_payload(wildcard_payload) != []


def test_unsigned_later_review_receipt_does_not_dos_valid_signed_pass() -> None:
    """PR 91 finding #3: an unsigned later Review Receipt cannot block a valid signed PASS."""
    payload = _passing()
    payload["comments"] = [
        {"createdAt": "2026-12-08T00:59:00Z", "body": _author_receipt()},
        {"createdAt": "2026-12-08T01:00:00Z", "body": _receipt(verdict="PASS")},
        {"createdAt": "2026-12-08T01:05:00Z", "body": _receipt(verdict="FAIL", signed=False)},
    ]
    assert evaluate_pr_merge_payload(payload) == []


def test_newest_verified_receipt_wins_over_junk_signature_marker() -> None:
    """Newer junk with an SSH marker cannot DoS a valid PASS; a newer valid FAIL still refuses."""
    junk = _receipt(verdict="FAIL").replace(
        "-----BEGIN SSH SIGNATURE-----\n", "-----BEGIN SSH SIGNATURE-----\nJUNK"
    )
    payload_junk = _passing()
    payload_junk["comments"] = [
        {"createdAt": "2026-12-08T00:59:00Z", "body": _author_receipt()},
        {"createdAt": "2026-12-08T01:00:00Z", "body": _receipt(verdict="PASS")},
        {"createdAt": "2026-12-08T01:05:00Z", "body": junk},
    ]
    assert evaluate_pr_merge_payload(payload_junk) == []

    payload_fail = _passing()
    payload_fail["comments"] = [
        {"createdAt": "2026-12-08T00:59:00Z", "body": _author_receipt()},
        {"createdAt": "2026-12-08T01:00:00Z", "body": _receipt(verdict="PASS")},
        {"createdAt": "2026-12-08T01:05:00Z", "body": _receipt(verdict="FAIL")},
    ]
    assert evaluate_pr_merge_payload(payload_fail) != []


def test_evaluate_pr_merge_payload_requires_all_checks_completed_and_green() -> None:
    # Exact rollup shape from d697e8a: Analyze (python) IN_PROGRESS while CodeQL is SUCCESS.
    in_progress = _passing()
    in_progress["statusCheckRollup"] = [
        {"name": "Repo Checks", "status": "COMPLETED", "conclusion": "SUCCESS"},
        {"name": "Analyze (actions)", "status": "COMPLETED", "conclusion": "SUCCESS"},
        {"name": "Analyze (python)", "status": "IN_PROGRESS", "conclusion": ""},
        {"name": "CodeQL", "status": "COMPLETED", "conclusion": "SUCCESS"},
    ]
    errs = evaluate_pr_merge_payload(in_progress)
    assert any("Analyze (python)" in e for e in errs)

    empty = _passing()
    empty["statusCheckRollup"] = []
    assert any("no CI checks" in e for e in evaluate_pr_merge_payload(empty))

    failed = _passing()
    failed["statusCheckRollup"] = [
        {"name": "Repo Checks", "status": "COMPLETED", "conclusion": "FAILURE"},
        {"name": "CodeQL", "status": "COMPLETED", "conclusion": "SUCCESS"},
    ]
    assert any("Repo Checks" in e for e in evaluate_pr_merge_payload(failed))

    neutral_ok = _passing()
    neutral_ok["statusCheckRollup"] = [
        {"name": "Repo Checks", "status": "COMPLETED", "conclusion": "SUCCESS"},
        {"name": "Optional", "status": "COMPLETED", "conclusion": "SKIPPED"},
    ]
    assert evaluate_pr_merge_payload(neutral_ok) == []

    # Pin all non-passing CheckRun conclusions & QUEUED status (seed 2).
    for conclusion in ("CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE"):
        bad = _passing()
        bad["statusCheckRollup"] = [
            {"name": "Lint", "status": "COMPLETED", "conclusion": conclusion},
        ]
        assert any("Lint" in e for e in evaluate_pr_merge_payload(bad))
    queued = _passing()
    queued["statusCheckRollup"] = [{"name": "Build", "status": "QUEUED", "conclusion": ""}]
    assert any("Build" in e for e in evaluate_pr_merge_payload(queued))

    # Pin StatusContext PENDING, EXPECTED, ERROR refused and SUCCESS accepted (seed 3).
    for state in ("PENDING", "EXPECTED", "ERROR"):
        ctx = _passing()
        ctx["statusCheckRollup"] = [{"context": "ci/ext", "state": state}]
        assert any("ci/ext" in e for e in evaluate_pr_merge_payload(ctx))
    ctx_ok = _passing()
    ctx_ok["statusCheckRollup"] = [{"context": "ci/ext", "state": "SUCCESS"}]
    assert evaluate_pr_merge_payload(ctx_ok) == []

    # Fail-open edges: non-dict-only rollup and all-SKIPPED rollup must refuse.
    non_dict = _passing()
    non_dict["statusCheckRollup"] = ["bogus", 123]
    assert any("no CI checks" in e for e in evaluate_pr_merge_payload(non_dict))
    all_skipped = _passing()
    all_skipped["statusCheckRollup"] = [
        {"name": "A", "status": "COMPLETED", "conclusion": "SKIPPED"},
        {"name": "B", "status": "COMPLETED", "conclusion": "SKIPPED"},
    ]
    assert any("SKIPPED" in e for e in evaluate_pr_merge_payload(all_skipped))


def test_subprocess_gh_alerts_merge_ref_errors_and_thread_paging() -> None:
    """Pin SubprocessGh merge-ref path, error raising (404/403/exit!=0), and GraphQL paging."""
    import json
    import subprocess

    import pytest

    from tau.adapters.gh_pr import SubprocessGh

    seen_argvs: list[list[str]] = []

    def fake_alerts_ok(argv: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        seen_argvs.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="0\n", stderr="")

    gh_ok = SubprocessGh(run=fake_alerts_ok)
    assert gh_ok.open_code_scanning_alerts(88) == 0
    assert seen_argvs[0] == [
        "gh",
        "api",
        "repos/{owner}/{repo}/code-scanning/alerts?ref=refs/pull/88/merge&state=open",
        "--jq",
        "length",
    ]

    def make_err_runner(rc: int, stderr: str) -> object:
        def _runner(argv: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(argv, rc, stdout="", stderr=stderr)

        return _runner

    for rc, stderr in ((1, "HTTP 404: Not Found"), (1, "HTTP 403: Forbidden"), (2, "boom")):
        gh_err = SubprocessGh(run=make_err_runner(rc, stderr))  # type: ignore[arg-type]
        with pytest.raises(RuntimeError, match="code-scanning alerts"):
            gh_err.open_code_scanning_alerts(88)

    gh_threads_err = SubprocessGh(run=make_err_runner(1, "err"))  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="reviewThreads"):
        gh_threads_err.unresolved_threads(88)

    pages = [
        {
            "data": {
                "repository": {
                    "pullRequest": {
                        "reviewThreads": {
                            "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
                            "nodes": [{"isResolved": True}] * 100,
                        }
                    }
                }
            }
        },
        {
            "data": {
                "repository": {
                    "pullRequest": {
                        "reviewThreads": {
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                            "nodes": [{"isResolved": False}, {"isResolved": False}],
                        }
                    }
                }
            }
        },
    ]
    call_idx = 0

    def fake_threads_pages(argv: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        nonlocal call_idx
        out = json.dumps(pages[call_idx])
        call_idx += 1
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

    assert SubprocessGh(run=fake_threads_pages).unresolved_threads(88) == 2
    assert call_idx == 2


def test_evaluate_pr_merge_payload_requires_verification_section_and_accepts_h2_receipt() -> None:
    missing = _passing()
    missing["body"] = "## Summary\nMissing verification section"
    assert any("Verification/Receipts" in err for err in evaluate_pr_merge_payload(missing))
    assert evaluate_pr_merge_payload(_passing()) == []


def test_evaluate_pr_merge_payload_requires_a_conventional_commit_title() -> None:
    """The PR title becomes the squash commit title, so it must be a Conventional Commit."""
    assert evaluate_pr_merge_payload(_passing("docs(models): add model-0007")) == []
    assert evaluate_pr_merge_payload(_passing("feat(tau-core)!: drop the old mail CLI")) == []
    for bad in ("model bus", "Docs: model", "docs(models) missing colon", "feat: " + "x" * 73, ""):
        errors = evaluate_pr_merge_payload(_passing(bad))
        assert any("Conventional Commits" in err for err in errors), bad
