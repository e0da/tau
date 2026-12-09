"""Typed contracts and outbound port for governed documentation loading."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class GovernedDocRecord:
    id: str
    kind: str
    status: str
    title: str
    path: str
    depends_on: tuple[str, ...] = ()
    supersedes: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()
    missing_evidence: tuple[str, ...] = ()


class DocsStore(Protocol):
    """Port for loading and schema-validating governed docs from disk."""

    def load_governed_docs(
        self, root: Path, schema_file: Path
    ) -> tuple[list[GovernedDocRecord], list[str]]: ...
