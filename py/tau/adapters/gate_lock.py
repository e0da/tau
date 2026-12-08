from __future__ import annotations

import contextlib
import fcntl
import json
import multiprocessing
import subprocess
import sys
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from tau.contracts.gate import D094Ref, GateVerdict, LockHolder

DEFAULT_GATE_DIR = Path.home() / ".cache" / "tau-gate"


def now_utc_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def git_tree_sha(root: Path) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD^{tree}"],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def read_holder(lock_path: Path) -> LockHolder | None:
    meta_path = lock_path.with_suffix(".holder.json")
    if not meta_path.exists():
        return None
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
        return LockHolder(
            pid=int(raw["pid"]),
            tree_sha=str(raw["tree_sha"]),
            started_at=str(raw["started_at"]),
        )
    except (ValueError, KeyError, OSError):
        return None


def _write_holder(lock_path: Path, holder: LockHolder) -> None:
    meta_path = lock_path.with_suffix(".holder.json")
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(
        json.dumps(
            {"pid": holder.pid, "tree_sha": holder.tree_sha, "started_at": holder.started_at}
        ),
        encoding="utf-8",
    )


def _clear_holder(lock_path: Path) -> None:
    with contextlib.suppress(OSError):
        lock_path.with_suffix(".holder.json").unlink()


@contextlib.contextmanager
def acquire_gate_lock(
    lock_path: Path,
    tree_sha: str,
    on_wait: TextIO | None = None,
) -> Generator[LockHolder]:
    """Acquire machine-wide flock; if held, report the current holder and wait."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            holder = read_holder(lock_path)
            if on_wait is not None and holder is not None:
                on_wait.write(
                    f"waiting on gate held by pid={holder.pid} "
                    f"tree={holder.tree_sha[:12]} since {holder.started_at}\n"
                )
                on_wait.flush()
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        mine = LockHolder(
            pid=multiprocessing.current_process().pid or 0,
            tree_sha=tree_sha,
            started_at=now_utc_iso(),
        )
        _write_holder(lock_path, mine)
        try:
            yield mine
        finally:
            _clear_holder(lock_path)
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def save_verdict(store_dir: Path, verdict: GateVerdict) -> Path:
    store_dir.mkdir(parents=True, exist_ok=True)
    out = store_dir / f"{verdict.tree_sha}.json"
    payload = {
        "tree_sha": verdict.tree_sha,
        "status": verdict.status,
        "killed": verdict.killed,
        "survived": verdict.survived,
        "run": {"id": verdict.run.id, "sha": verdict.run.sha, "at": verdict.run.at},
        "tree": {"id": verdict.tree.id, "sha": verdict.tree.sha, "at": verdict.tree.at},
        "engine": {"id": verdict.engine.id, "sha": verdict.engine.sha, "at": verdict.engine.at},
    }
    out.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return out


def load_verdict(store_dir: Path, tree_sha: str) -> GateVerdict | None:
    path = store_dir / f"{tree_sha}.json"
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    return GateVerdict(
        tree_sha=str(raw["tree_sha"]),
        status=raw["status"],
        killed=int(raw.get("killed", 0)),
        survived=int(raw.get("survived", 0)),
        run=D094Ref(**raw["run"]),
        tree=D094Ref(**raw["tree"]),
        engine=D094Ref(**raw["engine"]),
    )


def spawn_background_gate(root: Path, tree_sha: str, gate_dir: Path) -> int:
    """Spawn a detached background `tau gate run` process for tree_sha."""
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "tau.entrypoints.cli",
            "gate",
            "run",
            "--tree",
            tree_sha,
            "--gate-dir",
            str(gate_dir),
        ],
        cwd=str(root),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return proc.pid
