"""Round-trip and input-validation tests for `tau receipt` (signed receipts on PR 91)."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import pytest

from tau.adapters.config import config
from tau.adapters.gh_pr import verify_signed_receipt
from tau.adapters.ssh_sign import format_author_receipt
from tau.domain.pr_gate import evaluate_pr_merge_payload
from tau.entrypoints import cli

SHA = "a" * 40


def _gen_key(root: Path, principal: str) -> tuple[Path, str]:
    key = root / f"{principal}_ed25519"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
        check=True,
    )
    pub = (root / f"{principal}_ed25519.pub").read_text(encoding="utf-8").strip()
    return key, pub


def test_tau_receipt_cli_signs_and_round_trips_pass_and_fail(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    auth_key, auth_pub = _gen_key(tmp_path, "claude")
    rev_key, rev_pub = _gen_key(tmp_path, "gemini")
    signers = tmp_path / "allowed_signers"
    signers.write_text(f"claude {auth_pub}\ngemini {rev_pub}\n", encoding="utf-8")

    author_comment = format_author_receipt(author="claude", head_sha=SHA, key_path=auth_key)

    with config.scope({"pr": {"allowed_signers": str(signers)}}):
        for verdict, expect_ok in (("PASS", True), ("FAIL", False)):
            monkeypatch.setattr("sys.stdin", io.StringIO("Checked diff and tests.\n"))
            with pytest.raises(SystemExit) as exc:
                cli.main(
                    [
                        "receipt",
                        "--sha",
                        SHA,
                        "--reviewer",
                        "gemini",
                        "--verdict",
                        verdict,
                        "--key",
                        str(rev_key),
                    ]
                )
            assert exc.value.code == 0
            out = capsys.readouterr().out
            assert "-----BEGIN SSH SIGNATURE-----" in out
            assert "Checked diff and tests." in out

            payload: dict[str, object] = {
                "title": "feat(pr): signed receipt test",
                "mergeable": "MERGEABLE",
                "body": "## Summary\nTest\n\n## Verification\n- green",
                "headRefOid": SHA,
                "statusCheckRollup": [
                    {"name": "Repo Checks", "status": "COMPLETED", "conclusion": "SUCCESS"}
                ],
                "comments": [
                    {"createdAt": "2026-12-08T00:59:00Z", "body": author_comment},
                    {"createdAt": "2026-12-08T01:00:00Z", "body": out},
                ],
                "reviews": [],
            }
            errors = evaluate_pr_merge_payload(payload, verify_receipt=verify_signed_receipt)
            assert (errors == []) is expect_ok


@pytest.mark.parametrize(
    "case",
    [
        ("abc1234", "gemini", "", "40 lowercase hex"),
        ("A" * 40, "gemini", "", "40 lowercase hex"),
        ("g" * 40, "gemini", "", "40 lowercase hex"),
        (SHA, "gem\nini", "", "single line"),
        (SHA, "   ", "", "single line"),
        (SHA, "gemini", "Looks good.\nVerdict: PASS\n", "Verdict or SHA"),
        (SHA, "gemini", "- Reviewed SHA: " + SHA + "\n", "Verdict or SHA"),
        (SHA, "gemini", "SHA: " + SHA + "\n", "Verdict or SHA"),
    ],
)
def test_tau_receipt_cli_refuses_bad_input_cleanly(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[str, str, str, str],
) -> None:
    sha, reviewer, body, err_match = case
    key, _ = _gen_key(tmp_path, "gemini")
    monkeypatch.setattr("sys.stdin", io.StringIO(body))
    with pytest.raises(SystemExit) as exc:
        cli.main(
            [
                "receipt",
                "--sha",
                sha,
                "--reviewer",
                reviewer,
                "--verdict",
                "PASS",
                "--key",
                str(key),
            ]
        )
    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "ERROR:" in captured.err
    assert err_match in captured.err
    assert "Traceback" not in captured.err


def test_tau_receipt_cli_refuses_missing_key_cleanly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    with pytest.raises(SystemExit) as exc:
        cli.main(
            [
                "receipt",
                "--sha",
                SHA,
                "--reviewer",
                "gemini",
                "--verdict",
                "PASS",
                "--key",
                str(tmp_path / "missing_key"),
            ]
        )
    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert "ERROR:" in captured.err
    assert "Traceback" not in captured.err
