"""Git CLI adapter for spike-trunk peel operations."""

from __future__ import annotations

from pathlib import Path

from tau.contracts.peel_git import PeelError
from tau.contracts.process import Exit, Process


class CliGitPeel:
    """Implements `GitPeelPort` by running `git` through the `Process` port."""

    def __init__(self, process: Process, at: Path) -> None:
        self._process = process
        self._at = at

    def _git(self, *args: str, stdin: bytes = b"") -> Exit:
        done = self._process.run(["git", *args], cwd=self._at, stdin=stdin)
        if done.status != 0:
            stderr = done.stderr.decode(errors="replace").strip()
            raise PeelError(f"git {args[0]} exited {done.status}: {stderr}")
        return done

    def current_branch(self) -> str:
        name = self._git("rev-parse", "--abbrev-ref", "HEAD").out.strip()
        if not name or name == "HEAD":
            raise PeelError("Detached HEAD: specify --trunk explicitly or switch to a branch.")
        return name

    def default_branch(self) -> str:
        sym = self._process.run(
            ["git", "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"],
            cwd=self._at,
        )
        if sym.status == 0 and sym.out.strip():
            return sym.out.strip().removeprefix("origin/")
        return "main"

    def is_clean(self) -> bool:
        return not self._git("status", "--porcelain").out.strip()

    def branch_exists(self, branch: str) -> bool:
        done = self._process.run(
            ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
            cwd=self._at,
        )
        return done.status == 0

    def rev_parse(self, ref: str) -> str:
        return self._git("rev-parse", ref).out.strip()

    def switch_create(self, branch: str, start_point: str) -> None:
        self._git("switch", "-c", branch, start_point)

    def switch(self, branch: str) -> None:
        self._git("switch", branch)

    def restore_from(self, source: str, paths: tuple[str, ...]) -> None:
        self._git("restore", "--staged", "--worktree", f"--source={source}", "--", *paths)

    def restore_changed_from(self, source: str, paths: tuple[str, ...]) -> bool:
        changed = self._git(
            "diff",
            "--no-relative",
            "--no-renames",
            "--ignore-submodules=none",
            "--name-only",
            "-z",
            "HEAD",
            source,
            "--",
            *paths,
        ).stdout
        if not changed:
            return False
        pathspecs = b"".join(
            b":(top,literal)" + path + b"\0" for path in changed.split(b"\0") if path
        )
        self._git(
            "restore",
            "--staged",
            "--worktree",
            f"--source={source}",
            "--pathspec-from-file=-",
            "--pathspec-file-nul",
            stdin=pathspecs,
        )
        return True

    def commit(self, message: str, *, allow_empty: bool = False) -> str:
        args = ["commit", "-m", message]
        if allow_empty:
            args.append("--allow-empty")
        self._git(*args)
        return self.rev_parse("HEAD")

    def reset_soft(self, target: str) -> None:
        self._git("reset", "--soft", target)

    def rebase_onto(self, onto: str, upstream: str, branch: str, *, rerere: bool = True) -> str:
        prefix = ("-c", "rerere.enabled=true") if rerere else ()
        self._git(*prefix, "rebase", "--onto", onto, upstream, branch)
        return self.rev_parse(branch)

    def peel_chain(self, base: str, trunk: str) -> tuple[str, ...]:
        """Return local branches strictly between `base` and `trunk`, ordered base→trunk."""
        base_sha = self.rev_parse(base)
        trunk_sha = self.rev_parse(trunk)
        out = self._git(
            "for-each-ref",
            "--format=%(refname:short) %(objectname)",
            "refs/heads/",
        ).out
        candidates: list[tuple[int, str]] = []
        for line in out.splitlines():
            name, _, sha = line.partition(" ")
            if name in (base, trunk) or sha in (base_sha, trunk_sha):
                continue
            if self._is_ancestor(base_sha, sha) and self._is_ancestor(sha, trunk_sha):
                dist = int(self._git("rev-list", "--count", f"{base_sha}..{sha}").out.strip())
                candidates.append((dist, name))
        candidates.sort()
        return tuple(name for _, name in candidates)

    def _is_ancestor(self, ancestor: str, descendant: str) -> bool:
        done = self._process.run(
            ["git", "merge-base", "--is-ancestor", ancestor, descendant],
            cwd=self._at,
        )
        return done.status == 0

    def diff_names(self, start: str, end: str) -> tuple[str, ...]:
        out = self._git("diff", "--name-only", start, end).out
        return tuple(line for line in out.splitlines() if line)
