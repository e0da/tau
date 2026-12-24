"""Supported GitHub issue kind labels, proposal prefix rules, and body validation."""

from tau.domain.pr_gate import gfm_reference_errors

DEFAULT_PROPOSAL_PREFIX = "TEP"
PROPOSAL_KIND = "tep"

ISSUE_KINDS = frozenset(
    {
        "adr",
        "bug",
        "concern",
        "documentation",
        "enhancement",
        "initiative",
        "miss",
        "project",
        "retro-proposal",
        PROPOSAL_KIND,
    }
)


def validate_proposal_prefix(prefix: str) -> str:
    """Validate and normalize a per-project proposal display prefix (#735)."""
    cleaned = prefix.strip()
    if not cleaned or not cleaned.isascii() or not cleaned.isalnum():
        raise ValueError(
            f"Proposal prefix must be a non-empty ASCII alphanumeric token, got {prefix!r}."
        )
    return cleaned


def proposal_title_prefixes(prefix: str = DEFAULT_PROPOSAL_PREFIX) -> tuple[str, str]:
    """Return canonical title prefixes for a validated proposal display prefix (#735)."""
    cleaned = validate_proposal_prefix(prefix)
    return (f"{cleaned}:", f"{cleaned} ")


def format_proposal_title(title: str, *, proposal_prefix: str = DEFAULT_PROPOSAL_PREFIX) -> str:
    """Format and normalize a proposal issue title with its project prefix (#735)."""
    prefix = validate_proposal_prefix(proposal_prefix)
    cleaned_title = title.strip()
    if not cleaned_title:
        raise ValueError("Issue title must be non-empty.")

    lowered = cleaned_title.casefold()
    colon_prefix = f"{prefix.casefold()}:"
    space_prefix = f"{prefix.casefold()} "
    if lowered.startswith(colon_prefix):
        subject = cleaned_title[len(colon_prefix) :].strip()
    elif lowered.startswith(space_prefix):
        subject = cleaned_title[len(space_prefix) :].strip()
    else:
        subject = cleaned_title

    if not subject:
        raise ValueError("Proposal title must include a subject after the prefix.")
    return f"{prefix}: {subject}"


def issue_body_errors(body: str) -> tuple[str, ...]:
    """Validate an issue body before filing (#740)."""
    return gfm_reference_errors(body)
