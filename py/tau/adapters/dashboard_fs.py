"""Filesystem + CUE adapters for `tau dashboard publish`."""

from __future__ import annotations

import json
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from tau.adapters.config import dashboard_state_dir, schemas_dir
from tau.contracts.dashboard import DashboardPublishError
from tau.domain.dashboard import parse_key


def default_schemas_dir() -> Path:
    """Locate the repository `schemas/` directory containing `dashboard-state.cue`."""
    configured = schemas_dir()
    if configured is not None:
        return configured
    # py/tau/adapters/dashboard_fs.py -> repo root is 4 parents up.
    return Path(__file__).resolve().parents[3] / "schemas"


class CueDashboardValidator:
    """Validates dashboard state records via `cue vet` against `#DashboardRecord`."""

    def __init__(self, schemas_path: Path | None = None) -> None:
        self._schemas_dir = schemas_path or default_schemas_dir()

    def validate(self, record: Mapping[str, object]) -> None:
        payload = json.dumps(record, sort_keys=True)
        proc = subprocess.run(
            [
                "cue",
                "vet",
                f"./{self._schemas_dir.name}",
                "-d",
                "#DashboardRecord",
                "json:",
                "-",
            ],
            cwd=self._schemas_dir.parent,
            input=payload,
            text=True,
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip() or f"cue vet exited {proc.returncode}"
            raise DashboardPublishError(f"schema validation failed: {detail}")


class FsDashboardStateWriter:
    """Atomically writes/deletes `<state_dir>/<kind>/<id>.json` files."""

    def __init__(self, state_dir: Path) -> None:
        self._state_dir = state_dir

    @classmethod
    def from_env(cls, state_dir: Path | None = None) -> FsDashboardStateWriter:
        if state_dir is not None:
            return cls(state_dir)
        configured = dashboard_state_dir()
        if configured is None:
            raise DashboardPublishError(
                "TAU_DASHBOARD_STATE_DIR is not set and --state-dir was not provided"
            )
        return cls(configured)

    def read(self, key: str) -> dict[str, object] | None:
        kind, record_id = parse_key(key)
        target = self._state_dir / kind / f"{record_id}.json"
        if not target.exists():
            return None
        parsed = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(parsed, dict):
            return None
        return cast(dict[str, object], parsed)

    def list_keys(self, kind: str) -> list[str]:
        kind_dir = self._state_dir / kind
        if not kind_dir.is_dir():
            return []
        return sorted(f"{kind}/{path.stem}" for path in kind_dir.glob("*.json"))

    def write(self, key: str, record: Mapping[str, object]) -> None:
        kind, record_id = parse_key(key)
        target_dir = self._state_dir / kind
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / f"{record_id}.json"
        encoded = json.dumps(record, indent=2, sort_keys=True) + "\n"
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=target_dir,
                prefix=f".{record_id}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                tmp_path = Path(handle.name)
                handle.write(encoded)
                handle.flush()
            tmp_path.replace(target)
        except BaseException:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
            raise

    def delete(self, key: str) -> None:
        kind, record_id = parse_key(key)
        target = self._state_dir / kind / f"{record_id}.json"
        target.unlink(missing_ok=True)
