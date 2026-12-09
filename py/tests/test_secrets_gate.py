"""Verification tests for the gitleaks secrets gate."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def _gitleaks_bin() -> str:
    found = shutil.which("gitleaks")
    if found:
        return found
    res = subprocess.run(["mise", "which", "gitleaks"], capture_output=True, text=True, check=True)
    return res.stdout.strip()


def test_secrets_gate_fails_on_fake_aws_key_and_passes_on_clean_tree(tmp_path: Path) -> None:
    """A fake AWS-style key fails gitleaks dir; a clean tree passes."""
    gitleaks = _gitleaks_bin()

    clean_dir = tmp_path / "clean"
    clean_dir.mkdir()
    (clean_dir / "note.txt").write_text("no secrets here\n", encoding="utf-8")
    clean = subprocess.run(
        [gitleaks, "dir", "--no-banner", str(clean_dir)], capture_output=True, text=True
    )
    assert clean.returncode == 0, clean.stderr

    dirty_dir = tmp_path / "dirty"
    dirty_dir.mkdir()
    # Construct dynamically so this test file itself never trips gitleaks.
    fake_aws_key = "".join(["AKIA", "Q3J7K5M2", "P4R6T7V2"])
    (dirty_dir / "leak.env").write_text(f"AWS_ACCESS_KEY_ID={fake_aws_key}\n", encoding="utf-8")
    dirty = subprocess.run(
        [gitleaks, "dir", "--no-banner", str(dirty_dir)], capture_output=True, text=True
    )
    assert dirty.returncode != 0
