"""Tests for generic TEP-8 Ansible host roles and #551 maturity manifest."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, cast

from tau.composition import actions

REPO_ROOT = Path(__file__).resolve().parents[2]
ROLES_DIR = REPO_ROOT / "hosts" / "roles"
EXPECTED_ROLES = (
    "tau_checkout",
    "git_credentials",
    "harness_hooks",
    "worker_color",
    "unpushed_work",
    "nightly_drift",
)


def _load_yaml(path: Path) -> Any:
    raw = subprocess.check_output(
        ["cue", "export", str(path), "--out", "json"],
        text=True,
    )
    return json.loads(raw)


def test_all_generic_roles_valid_yaml_and_zero_retries() -> None:
    for role in EXPECTED_ROLES:
        defaults = _load_yaml(ROLES_DIR / role / "defaults" / "main.yml")
        tasks = _load_yaml(ROLES_DIR / role / "tasks" / "main.yml")
        assert isinstance(defaults, dict)
        assert isinstance(tasks, list) and tasks
        for task in cast(list[dict[str, Any]], tasks):
            assert isinstance(task, dict)
            assert task.get("retries", 0) == 0


def test_harness_hooks_role_is_strictly_harness_neutral() -> None:
    defaults = _load_yaml(ROLES_DIR / "harness_hooks" / "defaults" / "main.yml")
    tasks = _load_yaml(ROLES_DIR / "harness_hooks" / "tasks" / "main.yml")
    assert set(defaults["harness_hooks_harnesses"]) == {"antigravity", "codex", "claude"}
    assert defaults["harness_hooks_events"] == ["pre-tool-use", "session-start"]
    cmd = tasks[0]["ansible.builtin.command"]["cmd"]
    assert "tau harness-hook run" in cmd
    assert "--harness" in cmd


def test_worker_color_role_uses_rex_theme_action_and_default_palette() -> None:
    defaults = _load_yaml(ROLES_DIR / "worker_color" / "defaults" / "main.yml")
    tasks = _load_yaml(ROLES_DIR / "worker_color" / "tasks" / "main.yml")
    assert defaults["worker_color_rex_action"] == "com.superlogical.terminal.set_theme"
    assert len(defaults["worker_color_default_palette"]) >= 3
    assert "overlay_worker_color_cycle" in defaults["worker_color_cycle"]
    assert "rex do" in tasks[0]["ansible.builtin.command"]["cmd"]


def test_nightly_drift_role_is_unprivileged() -> None:
    defaults = _load_yaml(ROLES_DIR / "nightly_drift" / "defaults" / "main.yml")
    tasks = _load_yaml(ROLES_DIR / "nightly_drift" / "tasks" / "main.yml")
    assert "tau host check" in defaults["nightly_drift_command"]
    assert tasks[0]["become"] is False
    assert tasks[0]["retries"] == 0


def test_hosts_as_desired_state_maturity_manifest_passes() -> None:
    result = actions.maturity_check(REPO_ROOT, system="hosts-as-desired-state")
    assert result.ok, f"maturity check failed: {result.errors}"
    assert len(result.components) == 9
