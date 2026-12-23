"""The git port's driver: the `git` command, run through the process port."""

from __future__ import annotations

from pathlib import Path

from tau.contracts.git import Commit, GitError, WorktreeState
from tau.contracts.process import Exit, Process

_CLEAN_GIT_PREFIX: tuple[str, ...] = (
    "env",
    "-u",
    "GIT_DIR",
    "-u",
    "GIT_WORK_TREE",
    "-u",
    "GIT_INDEX_FILE",
    "-u",
    "GIT_COMMON_DIR",
    "git",
)


def _parse_porcelain_z(raw: bytes) -> tuple[bool, tuple[str, ...]]:
    """Parse `git status --porcelain=v1 -z --untracked-files=all` bytes."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise GitError(f"git status output is not valid UTF-8: {exc}") from exc

    records = text.split("\0")
    is_dirty = False
    untracked: list[str] = []
    idx = 0
    while idx < len(records):
        rec = records[idx]
        idx += 1
        if not rec:
            continue
        if rec.startswith("?? "):
            untracked.append(rec[3:])
            continue
        is_dirty = True
        if any(code in ("R", "C") for code in rec[:2]):
            idx += 1  # skip the NUL-delimited original path for rename/copy
    return is_dirty, tuple(untracked)


class CliGit:
    """git in the repository holding `at`."""

    def __init__(self, process: Process, at: Path) -> None:
        self._process = process
        self._at = at

    def _git(self, *args: str, stdin: bytes = b"") -> Exit:
        done = self._process.run(["git", *args], cwd=self._at, stdin=stdin)
        if done.status != 0:
            stderr = done.stderr.decode(errors="replace").strip()
            raise GitError(f"git {args[0]} exited {done.status}: {stderr}")
        return done

    def tags(self, pattern: str) -> tuple[str, ...]:
        return tuple(self._git("tag", "--list", pattern).out.splitlines())

    def log(self, path: str, *, since: str | None) -> tuple[Commit, ...]:
        revisions = f"{since}..HEAD" if since is not None else "HEAD"
        top = ":(top)" if path == "." else f":(top){path}"  # git reads `:(top).` as no path
        out = self._git("log", "-z", "--format=%s%x1f%b", revisions, "--", top).out
        return tuple(
            Commit(subject, body.rstrip("\n"))
            for subject, _, body in (record.partition("\x1f") for record in out.split("\0"))
            if subject
        )

    def has_commit(self, revision: str) -> bool:
        argv = ["git", "cat-file", "-e", f"{revision}^{{commit}}"]
        return self._process.run(argv, cwd=self._at).status == 0

    def fetch(self, revision: str) -> None:
        self._git("fetch", "-q", "origin", revision)

    def merge_base(self, one: str, other: str) -> str:
        return self._git("merge-base", one, other).out.strip()

    def patch_id(self, start: str, end: str) -> str:
        diff = self._git("diff", "--no-ext-diff", "--no-textconv", start, end).stdout
        # --verbatim keeps whitespace: in Python an indent is a code change.
        return self._git("patch-id", "--verbatim", stdin=diff).out.split(" ", 1)[0]

    def commit_files(self, revision: str) -> tuple[str, ...]:
        out = self._git("diff-tree", "--no-commit-id", "--name-only", "-r", "--root", revision).out
        return tuple(line for line in out.splitlines() if line)

    def worktree_state(self, path: Path | None = None) -> WorktreeState:
        """Inspect HEAD SHA, detached state, dirty flag, and untracked files of a worktree."""
        target = path if path is not None else self._at
        base = [*_CLEAN_GIT_PREFIX, "-C", str(target)]

        head_done = self._process.run([*base, "rev-parse", "HEAD"])
        if head_done.status != 0:
            stderr = head_done.stderr.decode(errors="replace").strip()
            raise GitError(f"git rev-parse HEAD failed ({head_done.status}): {stderr}")
        head_sha = head_done.out.strip()

        sym_done = self._process.run([*base, "symbolic-ref", "--short", "-q", "HEAD"])
        if sym_done.status == 0 and sym_done.out.strip():
            is_detached = False
            branch: str | None = sym_done.out.strip()
        elif sym_done.status == 1 and not sym_done.stderr.strip():
            is_detached = True
            branch = None
        else:
            stderr = sym_done.stderr.decode(errors="replace").strip()
            raise GitError(f"git symbolic-ref HEAD failed ({sym_done.status}): {stderr}")

        status_done = self._process.run(
            [*base, "status", "--porcelain=v1", "-z", "--untracked-files=all"]
        )
        if status_done.status != 0:
            stderr = status_done.stderr.decode(errors="replace").strip()
            raise GitError(f"git status failed ({status_done.status}): {stderr}")
        is_dirty, untracked = _parse_porcelain_z(status_done.stdout)

        return WorktreeState(
            head_sha=head_sha,
            is_detached=is_detached,
            is_dirty=is_dirty,
            untracked_files=untracked,
            branch=branch,
        )
