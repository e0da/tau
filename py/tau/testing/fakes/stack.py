"""In-memory fake for the `stack` port."""

from __future__ import annotations

from tau.contracts.pr import PRRef
from tau.contracts.stack import GraphiteBranchInfo, StackBranch


class FakeStackTool:
    """In-memory `StackTool` implementation for unit tests and conformance."""

    def __init__(
        self,
        *,
        current: str = "feat/a",
        branches: tuple[StackBranch, ...] = (),
        prs: tuple[PRRef, ...] = (),
        remote_heads: dict[str, str] | None = None,
        last_pushed_heads: dict[str, str] | None = None,
        merging: set[str] | None = None,
    ) -> None:
        self.current = current
        self.branches = list(branches)
        self.prs = list(prs)
        self.remote_heads = dict(remote_heads or {})
        self.last_pushed_heads = dict(last_pushed_heads or {})
        self.merging = set(merging or set())
        self.memberships: dict[int, str] = {}
        self.graphite: dict[str, GraphiteBranchInfo] | None = None
        self.rebased: list[tuple[str, str]] = []
        self.synced_local: list[tuple[str, tuple[str, ...]]] = []
        self.linked: list[tuple[str, str]] = []
        self.submitted: list[dict[str, object]] = []

    def current_branch(self) -> str:
        return self.current

    def stack_branches(self) -> tuple[StackBranch, ...]:
        return tuple(self.branches)

    def open_prs(self) -> tuple[PRRef, ...]:
        return tuple(self.prs)

    def remote_head(self, branch: str) -> str:
        return self.remote_heads.get(branch, "")

    def last_pushed_head(self, branch: str) -> str:
        return self.last_pushed_heads.get(branch, "")

    def downstack_merging(self, branch: str) -> bool:
        return branch in self.merging

    def rebase_onto(self, branch: str, target_base: str) -> None:
        self.rebased.append((branch, target_base))

    def sync_local_after_merge(self, merged_branch: str, upstack_branches: tuple[str, ...]) -> None:
        self.synced_local.append((merged_branch, upstack_branches))

    def link_branch(self, branch: str, parent: str) -> None:
        self.linked.append((branch, parent))

    def submit_pr(
        self,
        *,
        branch: str,
        base: str,
        title: str,
        body: str = "",
        draft: bool = False,
    ) -> int:
        self.submitted.append(
            {"branch": branch, "base": base, "title": title, "body": body, "draft": draft}
        )
        return 0

    def stack_memberships(self) -> dict[int, str]:
        return dict(self.memberships)

    def graphite_branches(self) -> dict[str, GraphiteBranchInfo] | None:
        return dict(self.graphite) if self.graphite is not None else None
