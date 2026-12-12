"""CliGitWorkspace adapter (TEP-0346): git clones, worktrees, and branches under agent_root."""

from __future__ import annotations

from pathlib import Path

from tau.contracts.git import BranchInfo, WorktreeInfo
from tau.contracts.process import Process
from tau.domain.lane import is_within_agent_root


class CliGitWorkspace:
    """GitWorkspace port backed by `git` CLI, strictly confined to `agent_root` (REQ-3)."""

    def __init__(self, process: Process, agent_root: str) -> None:
        self._process = process
        self._agent_root = str(Path(agent_root).expanduser().resolve())

    def _check_commondir(self, gitdir: Path, raw_path: str) -> None:
        commondir_file = gitdir / "commondir"
        if not (commondir_file.exists() or commondir_file.is_symlink()):
            return
        if commondir_file.is_symlink() or not is_within_agent_root(
            str(commondir_file.resolve()), self._agent_root
        ):
            raise ValueError(f"commondir for {raw_path!r} escapes {self._agent_root!r}")
        if commondir_file.is_file():
            target = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
            if target and not is_within_agent_root(
                str((gitdir / target).resolve()), self._agent_root
            ):
                raise ValueError(
                    f"commondir {target!r} for {raw_path!r} escapes {self._agent_root!r}"
                )

    def _check_git_meta(self, resolved: Path, raw_path: str) -> None:
        git_meta = resolved / ".git"
        if not (git_meta.exists() or git_meta.is_symlink()):
            self._check_commondir(resolved, raw_path)
            return
        if git_meta.is_symlink() or not is_within_agent_root(
            str(git_meta.resolve()), self._agent_root
        ):
            raise ValueError(
                f"git metadata for {raw_path!r} escapes configured agent_root {self._agent_root!r}"
            )
        gitdir = git_meta.resolve()
        if git_meta.is_file():
            for line in git_meta.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.startswith("gitdir:"):
                    continue
                target = line.removeprefix("gitdir:").strip()
                gitdir = (resolved / target).resolve()
                if not is_within_agent_root(str(gitdir), self._agent_root):
                    raise ValueError(
                        f"gitdir {target!r} for {raw_path!r} escapes {self._agent_root!r}"
                    )
                break
        self._check_commondir(gitdir, raw_path)

    def _require_in_root(self, path: str) -> str:
        resolved = Path(path).expanduser().resolve()
        resolved_str = str(resolved)
        if not is_within_agent_root(resolved_str, self._agent_root):
            raise ValueError(f"path {path!r} is outside configured agent_root {self._agent_root!r}")
        self._check_git_meta(resolved, path)
        return resolved_str

    def list_clones(self, root: str) -> tuple[str, ...]:
        base = Path(self._require_in_root(root))
        if not base.is_dir():
            return ()
        clones: list[str] = []
        for entry in sorted(base.iterdir()):
            if entry.is_symlink():
                continue
            resolved = entry.resolve()
            if not is_within_agent_root(str(resolved), self._agent_root) or not resolved.is_dir():
                continue
            git_dir = resolved / ".git"
            if (
                not git_dir.is_symlink()
                and git_dir.is_dir()
                and is_within_agent_root(str(git_dir.resolve()), self._agent_root)
            ):
                clones.append(str(resolved))
        return tuple(clones)

    def _is_clean(self, path: str) -> bool:
        safe_path = self._require_in_root(path)
        out = self._process.run(["git", "-C", safe_path, "status", "--porcelain"]).checked()
        return out.stdout.decode().strip() == ""

    def _unpushed_count(self, repo: str, branch: str) -> int:
        res = self._process.run(
            ["git", "-C", repo, "rev-list", "--count", f"{branch}", "--not", "--remotes"]
        )
        if res.status != 0:
            return 0
        raw = res.stdout.decode().strip()
        return int(raw) if raw.isdigit() else 0

    def list_worktrees(self, repo: str) -> tuple[WorktreeInfo, ...]:
        repo_path = self._require_in_root(repo)
        repo_name = Path(repo_path).name
        out = self._process.run(
            ["git", "-C", repo_path, "worktree", "list", "--porcelain"]
        ).checked()
        worktrees: list[WorktreeInfo] = []
        current_path: str | None = None
        current_branch: str | None = None
        is_bare = False

        def _flush() -> None:
            if current_path is None or is_bare:
                return
            resolved = str(Path(current_path).resolve())
            if not is_within_agent_root(resolved, self._agent_root):
                worktrees.append(
                    WorktreeInfo(
                        path=resolved,
                        repo=repo_name,
                        branch=current_branch,
                        clean=False,
                        unpushed_count=0,
                    )
                )
                return
            clean = self._is_clean(resolved)
            unpushed = self._unpushed_count(repo_path, current_branch) if current_branch else 0
            worktrees.append(
                WorktreeInfo(
                    path=resolved,
                    repo=repo_name,
                    branch=current_branch,
                    clean=clean,
                    unpushed_count=unpushed,
                )
            )

        for line in out.stdout.decode().splitlines():
            if line.startswith("worktree "):
                _flush()
                current_path = line.removeprefix("worktree ").strip()
                current_branch = None
                is_bare = False
            elif line.strip() == "bare":
                is_bare = True
            elif line.startswith("branch refs/heads/"):
                current_branch = line.removeprefix("branch refs/heads/").strip()
        _flush()
        return tuple(worktrees)

    def list_branches(self, repo: str) -> tuple[BranchInfo, ...]:
        repo_path = self._require_in_root(repo)
        repo_name = Path(repo_path).name
        out = self._process.run(
            ["git", "-C", repo_path, "for-each-ref", "--format=%(refname:short)", "refs/heads"]
        ).checked()
        branches: list[BranchInfo] = []
        for name in out.stdout.decode().splitlines():
            branch = name.strip()
            if not branch:
                continue
            branches.append(
                BranchInfo(
                    repo=repo_name,
                    branch=branch,
                    unpushed_count=self._unpushed_count(repo_path, branch),
                )
            )
        return tuple(branches)

    def add_worktree(self, repo: str, path: str, branch: str, base: str = "origin/main") -> None:
        repo_path = self._require_in_root(repo)
        wt_path = self._require_in_root(path)
        self._process.run(
            ["git", "-C", repo_path, "worktree", "add", wt_path, "-b", branch, base]
        ).checked()

    def remove_worktree(self, repo: str, path: str) -> None:
        repo_path = self._require_in_root(repo)
        wt_path = self._require_in_root(path)
        self._process.run(["git", "-C", repo_path, "worktree", "remove", wt_path]).checked()

    def delete_branch(self, repo: str, branch: str) -> None:
        repo_path = self._require_in_root(repo)
        self._process.run(["git", "-C", repo_path, "branch", "-d", branch]).checked()
