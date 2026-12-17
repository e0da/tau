"""Application action for the no-prose-docs check (`docs.no_prose`)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from tau.adapters.docs_fs import tracked_texts
from tau.domain.docs_migration import NoProseViolation, check_no_prose_docs


@dataclass(frozen=True, slots=True)
class NoProseResult:
    violations: tuple[NoProseViolation, ...]

    @property
    def ok(self) -> bool:
        return not self.violations


def check(root: Path) -> NoProseResult:
    """Fail if any non-core file under docs/ is not a valid one-line pointer."""
    return NoProseResult(violations=check_no_prose_docs(tracked_texts(root)))
