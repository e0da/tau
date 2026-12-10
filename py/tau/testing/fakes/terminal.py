"""A terminal with a fixed pane id that records each label it is given (TEP-0004)."""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID


@dataclass
class FakeTerminal:
    pane: UUID
    labels: list[str] = field(default_factory=list)

    def identity(self) -> UUID:
        return self.pane

    def rename(self, label: str) -> None:
        self.labels.append(label)
