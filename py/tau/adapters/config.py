"""Sole adapter allowed to consume tau.adapters.env to build typed ConfigStore instances."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from tau.adapters.env import get_env, snapshot
from tau.domain.config import ConfigMap, ConfigStore

_CI_ENV_KEYS: tuple[tuple[str, str], ...] = (
    ("event_name", "GITHUB_EVENT_NAME"),
    ("run_id", "GITHUB_RUN_ID"),
    ("repository", "GITHUB_REPOSITORY"),
    ("workflow", "GITHUB_WORKFLOW"),
    ("job", "GITHUB_JOB"),
    ("sha", "GITHUB_SHA"),
    ("job_status", "JOB_STATUS"),
)


def _env_layer() -> dict[str, object]:
    """Map known process environment variables into the canonical hierarchical config tree."""
    layer: dict[str, object] = {}

    chatgpt_out = get_env("CHATGPT_EXPORT_OUT")
    if chatgpt_out:
        layer["chatgpt"] = {"out_dir": chatgpt_out}

    xdg_data_home = get_env("XDG_DATA_HOME")
    if xdg_data_home:
        layer["xdg"] = {"data_home": xdg_data_home}

    ci_github: dict[str, object] = {}
    for field, env_key in _CI_ENV_KEYS:
        val = get_env(env_key)
        if val is not None:
            ci_github[field] = val
    if ci_github:
        layer["ci"] = {"github": ci_github}

    return layer


def _default_layer() -> dict[str, object]:
    return {
        "chatgpt": {
            "out_dir": str(Path.home() / "Documents" / "ChatGPT Exports"),
        },
        "xdg": {
            "data_home": str(Path.home() / ".local" / "share"),
        },
    }


def load_config(*overrides: ConfigMap) -> ConfigStore:
    """Assemble ConfigStore with precedence: consumer overrides > env > defaults."""
    return ConfigStore(*overrides, _env_layer(), _default_layer())


def subprocess_env(overrides: Mapping[str, str] | None = None) -> dict[str, str]:
    """Build a child-process env dict from parent env plus explicit overrides."""
    base = snapshot()
    if overrides:
        base.update(overrides)
    return base
