"""Rex adapter: label this pane's Rex block."""

from __future__ import annotations

import subprocess

from tau.adapters.config import config, subprocess_env


def rename_block(label: str) -> None:
    """Set this pane's Rex block label, so humans and agents see the endpoint's role."""
    subprocess.run(
        ["rex", "block", "rename", config.get("bus.endpoint"), label],
        check=True,
        env=subprocess_env(),
        capture_output=True,
    )
