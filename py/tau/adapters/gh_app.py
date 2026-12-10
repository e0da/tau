"""The review App's installation token, from `pr.review_token_command`."""

from __future__ import annotations

import shlex
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tau.adapters.config import config


def app_token(run: Callable[..., Any] = subprocess.run) -> str | None:
    """Run the configured token command; None when it is unset or prints nothing."""
    argv = shlex.split(str(config.get("pr.review_token_command") or ""))
    if not argv:
        return None
    if argv[0].startswith("~"):
        argv[0] = str(Path(argv[0]).expanduser())
    out = str(run(argv, text=True, capture_output=True, check=True).stdout).strip()
    return out or None
