"""Supported GitHub issue kind labels and body validation."""

from tau.domain.pr_gate import gfm_reference_errors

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
        "tep",
    }
)


def issue_body_errors(body: str) -> tuple[str, ...]:
    """Validate an issue body before filing (#740)."""
    return gfm_reference_errors(body)
