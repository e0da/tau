"""Local git blob reader, git-common-dir pass cache, and GIT_*-scrubbed check runner (#791)."""

from __future__ import annotations

import hashlib
import stat
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from tau.adapters.config import subprocess_env
from tau.contracts.git import GitError
from tau.contracts.process import Process


def scrub_git_env(env: Mapping[str, str]) -> dict[str, str]:
    """Return a copy of `env` with every `GIT_*` variable removed.

    Inside git hooks, git exports GIT_DIR, GIT_INDEX_FILE, GIT_WORK_TREE,
    GIT_CONFIG_PARAMETERS, and related variables. Stripping all GIT_* keys ensures
    child checks (including tests that create temporary git repos) never act on
    the hook's repository.
    """
    return {key: value for key, value in env.items() if not key.startswith("GIT_")}


_LS_TREE_META_FIELDS = 3
_LS_FILES_STAGE_FIELDS = 3


def _git_blob_oid(data: bytes) -> str:
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data, usedforsecurity=False).hexdigest()


def _normalize_git_mode(raw_mode: str) -> str | None:
    if raw_mode == "120000":
        return "120000"
    if raw_mode.startswith("100"):
        return "100755" if (int(raw_mode, 8) & 0o111) else "100644"
    return None


def _path_blob_token(path: Path) -> str | None:
    try:
        st = path.lstat()
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode):
        oid = _git_blob_oid(path.readlink().as_posix().encode("utf-8"))
        return f"120000:{oid}"
    if stat.S_ISREG(st.st_mode):
        mode = "100755" if (st.st_mode & 0o111) else "100644"
        oid = _git_blob_oid(path.read_bytes())
        return f"{mode}:{oid}"
    return None


class LocalGateRunner:
    """`GateRunner` backed by local git, `<git-common-dir>/tau-gate/passed/`, and `Process`."""

    def __init__(
        self,
        *,
        process: Process,
        repo_root: Path | None = None,
        env_provider: Callable[[], Mapping[str, str]] = subprocess_env,
    ) -> None:
        self._process = process
        self._env_provider = env_provider
        self._repo_root = repo_root
        self._cache_dir: Path | None = None

    def _root(self) -> Path:
        if self._repo_root is None:
            done = self._process.run(["git", "rev-parse", "--show-toplevel"])
            if done.status != 0:
                stderr = done.stderr.decode(errors="replace").strip()
                raise GitError(f"git rev-parse --show-toplevel failed: {stderr}")
            self._repo_root = Path(done.out.strip())
        return self._repo_root

    def _resolve_cache_dir(self) -> Path:
        if self._cache_dir is None:
            done = self._process.run(
                ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                cwd=self._root(),
            )
            if done.status != 0:
                stderr = done.stderr.decode(errors="replace").strip()
                raise GitError(f"git rev-parse --git-common-dir failed: {stderr}")
            self._cache_dir = Path(done.out.strip()) / "tau-gate" / "passed"
        return self._cache_dir

    def worktree_blobs(self) -> dict[str, str]:
        root = self._root()
        done = self._process.run(
            ["git", "ls-files", "-co", "--exclude-standard", "-z"],
            cwd=root,
        )
        if done.status != 0:
            stderr = done.stderr.decode(errors="replace").strip()
            raise GitError(f"git ls-files failed: {stderr}")
        blobs: dict[str, str] = {}
        for rel in done.stdout.decode("utf-8").split("\0"):
            if not rel:
                continue
            token = _path_blob_token(root / rel)
            if token is not None:
                blobs[rel] = token
        return blobs

    def staged_blobs(self) -> dict[str, str]:
        done = self._process.run(["git", "ls-files", "-s", "-z"], cwd=self._root())
        if done.status != 0:
            stderr = done.stderr.decode(errors="replace").strip()
            raise GitError(f"git ls-files -s failed: {stderr}")
        blobs: dict[str, str] = {}
        for entry in done.stdout.decode("utf-8").split("\0"):
            if not entry:
                continue
            meta, path = entry.split("\t", 1)
            parts = meta.split()
            if len(parts) >= _LS_FILES_STAGE_FIELDS and parts[2] == "0":
                mode = _normalize_git_mode(parts[0])
                if mode is not None:
                    blobs[path] = f"{mode}:{parts[1]}"
        return blobs

    def head_blobs(self) -> dict[str, str]:
        root = self._root()
        verify = self._process.run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=root)
        if verify.status != 0:
            return {}
        done = self._process.run(["git", "ls-tree", "-r", "-z", "HEAD"], cwd=root)
        if done.status != 0:
            stderr = done.stderr.decode(errors="replace").strip()
            raise GitError(f"git ls-tree failed: {stderr}")
        blobs: dict[str, str] = {}
        for entry in done.stdout.decode("utf-8").split("\0"):
            if not entry:
                continue
            meta, path = entry.split("\t", 1)
            parts = meta.split()
            if len(parts) >= _LS_TREE_META_FIELDS and parts[1] == "blob":
                mode = _normalize_git_mode(parts[0])
                if mode is not None:
                    blobs[path] = f"{mode}:{parts[2]}"
        return blobs

    def cache_has_passed(self, key: str) -> bool:
        return (self._resolve_cache_dir() / key).is_file()

    def cache_mark_passed(self, key: str) -> None:
        cache_dir = self._resolve_cache_dir()
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / key).touch()

    def run_check(self, argv: Sequence[str], *, cwd_rel: str = ".") -> int:
        target_cwd = self._root() if cwd_rel == "." else self._root() / cwd_rel
        clean_env = scrub_git_env(self._env_provider())
        done = self._process.run(argv, cwd=target_cwd, env=clean_env)
        if done.status != 0:
            if done.stdout:
                sys.stdout.buffer.write(done.stdout)
                sys.stdout.buffer.flush()
            if done.stderr:
                sys.stderr.buffer.write(done.stderr)
                sys.stderr.buffer.flush()
        return done.status
