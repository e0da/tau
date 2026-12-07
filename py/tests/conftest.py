"""Hermetic test isolation for the shared contextual tau config surface."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tau.adapters import env
from tau.adapters.config import reload_config


@pytest.fixture(autouse=True)
def _isolate_shared_config(tmp_path: Path) -> Iterator[None]:
    """Isolate shared config from host ~/.config/tau/config.toml and host env across all tests."""
    missing = tmp_path / "absent.toml"
    with env.scope(
        {
            "XDG_CONFIG_HOME": str(tmp_path),
            "XDG_DATA_HOME": None,
            "CHATGPT_EXPORT_OUT": None,
        }
    ):
        reload_config(config_file=missing)
        yield
