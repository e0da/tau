"""Pure domain validation and status summarization for spike-trunk peels."""

from __future__ import annotations

from tau.contracts.peel_git import InvalidPeelInputError, PeelStatus


def validate_branch_name(name: str, *, role: str) -> str:
    """Ensure a branch name is non-empty and free of whitespace."""
    cleaned = name.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        raise InvalidPeelInputError(f"Invalid {role} branch name: {name!r}")
    return cleaned


def validate_paths(paths: tuple[str, ...]) -> tuple[str, ...]:
    """Ensure at least one non-empty path is provided, deduplicated in order."""
    cleaned = tuple(dict.fromkeys(p.strip() for p in paths if p.strip()))
    if not cleaned:
        raise InvalidPeelInputError("At least one path is required.")
    return cleaned


def validate_commit_message(message: str) -> str:
    """Ensure a commit message is non-empty."""
    cleaned = message.strip()
    if not cleaned:
        raise InvalidPeelInputError("Commit message must not be empty.")
    return cleaned


def resolve_trunk_and_base(
    trunk: str | None,
    base: str | None,
    *,
    current_branch: str,
    default_branch: str,
) -> tuple[str, str]:
    """Resolve trunk and base branch names and reject identical trunk/base."""
    resolved_trunk = validate_branch_name(
        trunk if trunk is not None else current_branch, role="trunk"
    )
    resolved_base = validate_branch_name(base if base is not None else default_branch, role="base")
    if resolved_trunk == resolved_base:
        raise InvalidPeelInputError(
            f"Trunk and base branch must differ (both resolved to {resolved_trunk!r})."
        )
    return resolved_trunk, resolved_base


def summarize_peel_status(
    *,
    trunk: str,
    base: str,
    peels: tuple[str, ...],
    remaining_paths: tuple[str, ...],
) -> PeelStatus:
    """Build a PeelStatus from ordered peels and remaining unpeeled paths."""
    top_peel = peels[-1] if peels else None
    return PeelStatus(
        trunk=trunk,
        base=base,
        peels=peels,
        top_peel=top_peel,
        remaining_paths=remaining_paths,
    )
