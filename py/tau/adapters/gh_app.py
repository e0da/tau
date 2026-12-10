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
    command = str(config.get("pr.review_token_command") or "")
    if not command:
        return None
    argv = [str(Path(part).expanduser()) for part in shlex.split(command)]
    out = str(run(argv, text=True, capture_output=True, check=True).stdout).strip()
    return out or None
