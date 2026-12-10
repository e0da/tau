from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import multiprocessing
import signal
import subprocess
import sys
import tempfile
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType
from typing import TextIO

from tau.contracts.gate import D094Ref, GateVerdict, LockHolder

DEFAULT_GATE_DIR = Path.home() / ".cache" / "tau-gate"
_HELD_LOCKS: set[str] = set()


def now_utc_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def repo_cache_dir(gate_dir: Path, root: Path) -> Path:
    """Key verdicts & mut-cache by repo identity; gate.lock stays machine-wide."""
    repo_id = hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:12]
    return gate_dir / "repos" / repo_id


def git_tree_sha(root: Path, rev: str = "HEAD") -> str:
    proc = subprocess.run(
        [
            "env",
            "-u",
            "GIT_DIR",
            "-u",
            "GIT_WORK_TREE",
            "-u",
            "GIT_INDEX_FILE",
            "git",
            "-C",
            str(root),
            "rev-parse",
            "--verify",
            f"{rev}^{{tree}}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise ValueError(f"Invalid git tree/ref: {rev}")
    return proc.stdout.strip()


@contextlib.contextmanager
def export_tree_to_tempdir(root: Path, tree_sha: str) -> Generator[Path]:
    """Check out exact git tree_sha into an isolated detached worktree (never dirty tree)."""
    verified = git_tree_sha(root, tree_sha)
    if verified != tree_sha:
        raise ValueError(f"Tree SHA mismatch: requested {tree_sha}, resolved {verified}")
    git_clean = ["env", "-u", "GIT_DIR", "-u", "GIT_WORK_TREE", "-u", "GIT_INDEX_FILE", "git"]
    parent_proc = subprocess.run(
        [*git_clean, "-C", str(root), "rev-parse", "--verify", "HEAD~1"],
        capture_output=True,
        text=True,
        check=False,
    )
    commit_cmd = [*git_clean, "-C", str(root), "commit-tree", tree_sha]
    if parent_proc.returncode == 0 and parent_proc.stdout.strip():
        commit_cmd.extend(["-p", parent_proc.stdout.strip()])
    commit_cmd.extend(["-m", "tau-gate snapshot"])
    commit_proc = subprocess.run(commit_cmd, capture_output=True, text=True, check=True)
    snap_commit = commit_proc.stdout.strip()
    with tempfile.TemporaryDirectory(prefix="tau-gate-wt-") as tmp:
        dest = (Path(tmp) / "tree").resolve()
        subprocess.run(
            [*git_clean, "-C", str(root), "worktree", "add", "--detach", str(dest), snap_commit],
            capture_output=True,
            text=True,
            check=True,
        )

        def _cleanup() -> None:
            subprocess.run(
                [*git_clean, "-C", str(root), "worktree", "remove", "--force", str(dest)],
                capture_output=True,
                check=False,
            )

        def _on_term(_signum: int, _frame: FrameType | None) -> None:
            _cleanup()
            raise SystemExit(143)

        prev_term = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, _on_term)
        try:
            yield dest
        finally:
            signal.signal(signal.SIGTERM, prev_term)
            _cleanup()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pid = multiprocessing.current_process().pid or 0
    tmp_path = path.with_suffix(f"{path.suffix}.tmp.{pid}")
    with tmp_path.open("w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
    tmp_path.replace(path)


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    proc = subprocess.run(["kill", "-0", str(pid)], capture_output=True, check=False)
    return proc.returncode == 0


def read_holder(lock_path: Path) -> LockHolder | None:
    meta_path = lock_path.with_suffix(".holder.json")
    if not meta_path.exists():
        return None
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
        pid = int(raw["pid"])
        if not _pid_is_alive(pid):
            return None
        return LockHolder(
            pid=pid,
            tree_sha=str(raw["tree_sha"]),
            started_at=str(raw["started_at"]),
        )
    except (ValueError, KeyError, OSError):
        return None


def _write_holder(lock_path: Path, holder: LockHolder) -> None:
    meta_path = lock_path.with_suffix(".holder.json")
    payload = json.dumps(
        {"pid": holder.pid, "tree_sha": holder.tree_sha, "started_at": holder.started_at}
    )
    _atomic_write_text(meta_path, payload)


def _clear_holder(lock_path: Path) -> None:
    with contextlib.suppress(OSError):
        lock_path.with_suffix(".holder.json").unlink()


@contextlib.contextmanager
def acquire_gate_lock(
    lock_path: Path,
    tree_sha: str,
    on_wait: TextIO | None = None,
) -> Generator[LockHolder]:
    """Acquire machine-wide flock; fail fast on re-entrant acquisition in same process."""
    resolved = str(lock_path.resolve())
    if resolved in _HELD_LOCKS:
        raise RuntimeError(
            f"Re-entrant gate lock acquisition on {lock_path}; use a private --gate-dir in tests."
        )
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
        _HELD_LOCKS.add(resolved)
        try:
            yield mine
        finally:
            _HELD_LOCKS.discard(resolved)
            _clear_holder(lock_path)
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def save_verdict(store_dir: Path, verdict: GateVerdict) -> Path:
    out = store_dir / f"{verdict.tree_sha}.json"
    payload = {
        "tree_sha": verdict.tree_sha,
        "status": verdict.status,
        "killed": verdict.killed,
        "survived": verdict.survived,
        "survivors": list(verdict.survivors),
        "run": {"id": verdict.run.id, "sha": verdict.run.sha, "at": verdict.run.at},
        "tree": {"id": verdict.tree.id, "sha": verdict.tree.sha, "at": verdict.tree.at},
        "engine": {"id": verdict.engine.id, "sha": verdict.engine.sha, "at": verdict.engine.at},
    }
    _atomic_write_text(out, json.dumps(payload, indent=2, sort_keys=True))
    return out


def load_verdict(store_dir: Path, tree_sha: str) -> GateVerdict | None:
    path = store_dir / f"{tree_sha}.json"
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return GateVerdict(
            tree_sha=str(raw["tree_sha"]),
            status=raw["status"],
            killed=int(raw.get("killed", 0)),
            survived=int(raw.get("survived", 0)),
            survivors=tuple(str(s) for s in raw.get("survivors", ())),
            run=D094Ref(**raw["run"]),
            tree=D094Ref(**raw["tree"]),
            engine=D094Ref(**raw["engine"]),
        )
    except (ValueError, KeyError, TypeError, OSError):
        return None


def _git_run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    git_clean = ["env", "-u", "GIT_DIR", "-u", "GIT_WORK_TREE", "-u", "GIT_INDEX_FILE", "git"]
    return subprocess.run(
        [*git_clean, "-C", str(root), *args], capture_output=True, text=True, check=False
    )


def _git_lines(root: Path, *args: str) -> list[str] | None:
    proc = _git_run(root, *args)
    return proc.stdout.splitlines() if proc.returncode == 0 else None


def _introduced_base(root: Path, target_sha: str) -> tuple[bool, str | None]:
    """Find the commit beneath what a push introduces: the commits no remote ref has yet.

    Returns (decided, base). Without remote refs nothing is decided. A target the remote
    already has is its own base. A merge or a root commit among the new ones has no single
    base, so the whole tree is judged.
    """
    if not _git_lines(root, "for-each-ref", "--count=1", "refs/remotes"):
        return False, None
    new = _git_lines(root, "rev-list", target_sha, "--not", "--remotes")
    if new == []:
        return True, target_sha
    merges = _git_lines(root, "rev-list", "--min-parents=2", target_sha, "--not", "--remotes")
    line = (_git_lines(root, "rev-list", "--parents", "-n1", new[-1]) if new else None) or [""]
    parents = line[0].split()[1:]
    single = new is not None and merges == [] and len(parents) == 1
    return True, parents[0] if single else None


def resolve_diff_base(
    root: Path, remote_sha: str | None = None, target_ref: str = "HEAD"
) -> str | None:
    """Resolve the base for diff-scoped gating: what the push introduces, else a merge-base.

    After a rebase, merge-base with the old remote head sits beneath everything the branch
    was rebased onto, so when remote refs exist the commits none of them has decide the base.
    """
    git_clean = ["env", "-u", "GIT_DIR", "-u", "GIT_WORK_TREE", "-u", "GIT_INDEX_FILE", "git"]
    head_proc = subprocess.run(
        [*git_clean, "-C", str(root), "rev-parse", target_ref],
        capture_output=True,
        text=True,
        check=False,
    )
    target_sha = head_proc.stdout.strip() if head_proc.returncode == 0 else ""
    if target_sha:
        decided, base = _introduced_base(root, target_sha)
        if decided:
            return base
    for ref, allow_same in ((remote_sha, True), ("origin/main", True), ("main", False)):
        if not ref:
            continue
        proc = subprocess.run(
            [*git_clean, "-C", str(root), "merge-base", target_ref, ref],
            capture_output=True,
            text=True,
            check=False,
        )
        mb = proc.stdout.strip()
        if proc.returncode == 0 and mb and (allow_same or mb != target_sha):
            return mb
    return None


_SWEEPS_ALL = frozenset({"py/pyproject.toml", "py/uv.lock", "mise.toml"})


def has_mutable_changes(repo_root: Path, diff_base: str | None, target_ref: str = "HEAD") -> bool:
    """Return True if diff_base..target_ref can change which domain mutants survive.

    Domain code, anything under py/tests (tests, conftest, fixtures) and the files that
    configure every run. A test that reads a repo file outside py/ is not tracked here;
    only a full mutation run sees that.
    """
    if not diff_base:
        return True
    changed = _git_lines(repo_root, "diff", "--name-only", f"{diff_base}..{target_ref}")
    if changed is None:
        return True
    return any(
        path in _SWEEPS_ALL or path.startswith(("py/tau/domain/", "py/tests/")) for path in changed
    )


def _parse_mut_json(stdout: str) -> tuple[bool, int, int, int, tuple[str, ...]]:
    try:
        start = stdout.rfind("\n{")
        raw_json = stdout[start + 1 :] if start != -1 else stdout
        data = json.loads(raw_json)
        surv_names = tuple(
            [
                *(
                    f"{s['module']}:{s['lineno']} {s['qualname']} ({s['description']})"
                    for s in data.get("survivors", ())
                ),
                *(
                    f"{u['module']}:{u['lineno']} {u['qualname']} ({u['description']}) [uncovered]"
                    for u in data.get("uncovered", ())
                ),
            ]
        )
        return True, int(data["total"]), int(data["killed"]), int(data["survived"]), surv_names
    except (ValueError, KeyError, TypeError):
        return False, 0, 0, 0, ()


def run_mut_in_exported_tree(
    exported_tree: Path, repo_dir: Path, diff_base: str | None = None
) -> tuple[bool, int, int, int, tuple[str, ...]]:
    """Run baseline pytest then diff-scoped tau mut in exported_tree."""
    if not has_mutable_changes(exported_tree, diff_base):
        return True, 0, 0, 0, ()
    py_env = f"PYTHONPATH={exported_tree / 'py'}"
    base = subprocess.run(
        ["env", py_env, sys.executable, "-m", "pytest", "-q", str(exported_tree / "py" / "tests")],
        cwd=str(exported_tree),
        capture_output=True,
        text=True,
        check=False,
    )
    if base.returncode != 0:
        return False, 0, 0, 0, ()
    cmd = [
        "env",
        py_env,
        sys.executable,
        "-m",
        "tau.entrypoints.cli",
        "mut",
        "--cache",
        str(repo_dir / "mut-cache.json"),
        "--json",
    ]
    if diff_base:
        cmd.extend(["--diff", diff_base])
    proc = subprocess.run(cmd, cwd=str(exported_tree), capture_output=True, text=True, check=False)
    parsed = _parse_mut_json(proc.stdout)
    if parsed[0]:
        return parsed
    return False, 0, 0, 0, ()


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
