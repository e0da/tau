"""Application actions for `tau git peel {new,fix,sync,status}`."""

from __future__ import annotations

from tau.contracts.peel_git import (
    GitPeelPort,
    InvalidPeelInputError,
    PeelError,
    PeelFixResult,
    PeelNewResult,
    PeelStatus,
    PeelSyncResult,
)
from tau.domain.git_peel import (
    resolve_trunk_and_base,
    summarize_peel_status,
    validate_branch_name,
    validate_commit_message,
    validate_paths,
)


def new(
    *,
    peel_git: GitPeelPort,
    branch: str,
    paths: tuple[str, ...],
    message: str,
    trunk: str | None = None,
    base: str | None = None,
) -> PeelNewResult:
    """Extract a peel branch from `trunk` onto `base`, then re-base `trunk` onto the peel."""
    peel_branch = validate_branch_name(branch, role="peel")
    peel_paths = validate_paths(paths)
    commit_msg = validate_commit_message(message)
    resolved_trunk, resolved_base = resolve_trunk_and_base(
        trunk,
        base,
        current_branch=peel_git.current_branch(),
        default_branch=peel_git.default_branch(),
    )
    if not peel_git.is_clean():
        raise PeelError("Working tree is dirty; commit or stash changes before peeling.")
    if peel_git.branch_exists(peel_branch):
        raise InvalidPeelInputError(f"Peel branch already exists: {peel_branch!r}")

    peel_git.switch_create(peel_branch, resolved_base)
    peel_git.restore_from(resolved_trunk, peel_paths)
    peel_sha = peel_git.commit(commit_msg)

    peel_git.switch(resolved_trunk)
    peel_git.reset_soft(peel_branch)
    trunk_sha = peel_git.commit(f"wip: remaining spike above {peel_branch}", allow_empty=True)
    return PeelNewResult(
        branch=peel_branch,
        base=resolved_base,
        trunk=resolved_trunk,
        paths=peel_paths,
        peel_sha=peel_sha,
        trunk_sha=trunk_sha,
    )


def fix(
    *,
    peel_git: GitPeelPort,
    branch: str,
    paths: tuple[str, ...],
    trunk: str | None = None,
    message: str | None = None,
) -> PeelFixResult:
    """Append a review-fix commit to an existing peel using paths from the spike trunk."""
    peel_branch = validate_branch_name(branch, role="peel")
    fix_paths = validate_paths(paths)
    commit_msg = validate_commit_message(
        "fix: apply peel review feedback" if message is None else message
    )
    resolved_trunk = validate_branch_name(
        trunk if trunk is not None else peel_git.current_branch(),
        role="trunk",
    )
    if not peel_git.is_clean():
        raise PeelError("Working tree is dirty; commit fixes in trunk before running peel fix.")
    if not peel_git.branch_exists(peel_branch):
        raise InvalidPeelInputError(f"Peel branch does not exist: {peel_branch!r}")

    peel_git.switch(peel_branch)
    peel_git.restore_from(resolved_trunk, fix_paths)
    peel_sha = peel_git.rev_parse("HEAD") if peel_git.is_clean() else peel_git.commit(commit_msg)
    peel_git.switch(resolved_trunk)
    return PeelFixResult(
        branch=peel_branch,
        trunk=resolved_trunk,
        paths=fix_paths,
        peel_sha=peel_sha,
    )


def sync(
    *,
    peel_git: GitPeelPort,
    top_merged_peel: str,
    trunk: str | None = None,
    base: str | None = None,
) -> PeelSyncResult:
    """Rebase `trunk` onto `base` dropping commits up to `top_merged_peel` with rerere enabled."""
    merged_peel = validate_branch_name(top_merged_peel, role="top_merged_peel")
    resolved_trunk, resolved_base = resolve_trunk_and_base(
        trunk,
        base,
        current_branch=peel_git.current_branch(),
        default_branch=peel_git.default_branch(),
    )
    if not peel_git.is_clean():
        raise PeelError("Working tree is dirty; commit or stash changes before syncing.")
    trunk_sha = peel_git.rebase_onto(resolved_base, merged_peel, resolved_trunk, rerere=True)
    return PeelSyncResult(
        top_merged_peel=merged_peel,
        base=resolved_base,
        trunk=resolved_trunk,
        trunk_sha=trunk_sha,
    )


def status(
    *,
    peel_git: GitPeelPort,
    trunk: str | None = None,
    base: str | None = None,
) -> PeelStatus:
    """Inspect the peel chain between `base` and `trunk` and remaining unpeeled paths."""
    resolved_trunk, resolved_base = resolve_trunk_and_base(
        trunk,
        base,
        current_branch=peel_git.current_branch(),
        default_branch=peel_git.default_branch(),
    )
    peels = peel_git.peel_chain(resolved_base, resolved_trunk)
    compare_ref = peels[-1] if peels else resolved_base
    remaining = peel_git.diff_names(compare_ref, resolved_trunk)
    return summarize_peel_status(
        trunk=resolved_trunk,
        base=resolved_base,
        peels=peels,
        remaining_paths=remaining,
    )
