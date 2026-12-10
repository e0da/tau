"""Rex terminal driver: a pane is its Rex block, named by `$REX_BLOCK`."""

from __future__ import annotations

import re
from uuid import UUID

from tau.contracts.process import Process

_BLOCK_RE = re.compile(r"^block:([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$")


class RexTerminal:
    """Terminal backed by Rex: the pane is the block's UUID; rename labels the block."""

    def __init__(self, block: str, process: Process) -> None:
        self._raw = block
        self._process = process

    def _block(self) -> str:
        match = _BLOCK_RE.match(self._raw)
        if match is None:
            raise ValueError(f"REX_BLOCK is not a Rex block id: {self._raw!r}")
        return match.group(1)

    def identity(self) -> UUID:
        return UUID(self._block())

    def rename(self, label: str) -> None:
        self._process.run(["rex", "block", "rename", f"block:{self._block()}", label]).checked()
