"""Runs one CI stage as a subprocess, inheriting the CI job's environment and output."""

from __future__ import annotations

import subprocess


def run_stage(argv: tuple[str, ...]) -> int:
    return subprocess.run(argv, check=False).returncode
