"""Hermetic test isolation for the shared contextual tau config surface."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tau.adapters import env
from tau.adapters.config import MANAGED_ENV_KEYS, reload_config


@pytest.fixture(autouse=True)
def _isolate_shared_config(tmp_path: Path) -> Iterator[None]:
    """Isolate shared config from host ~/.config/tau/config.toml and all managed env vars."""
    missing = tmp_path / "absent.toml"
    overrides: dict[str, str | None] = dict.fromkeys(MANAGED_ENV_KEYS, None)
    overrides["XDG_CONFIG_HOME"] = str(tmp_path)
    with env.scope(overrides):
        reload_config(config_file=missing)
        yield
