"""Rex terminal driver: a pane is its Rex block, read from $REX_BLOCK."""

from __future__ import annotations

import re
import subprocess
from uuid import UUID

from tau.adapters.config import config, subprocess_env
from tau.domain.bus import member_id

_BLOCK_RE = re.compile(r"^block:([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$")


class RexTerminal:
    """Terminal backed by Rex: identity is the member id over the block UUID; rename labels it."""

    def _block(self) -> str:
        raw = config.get("rex.block")
        match = _BLOCK_RE.match(raw)
        if match is None:
            raise ValueError(f"REX_BLOCK is not a Rex block id: {raw!r}")
        return match.group(1)

    def identity(self) -> str:
        return member_id(UUID(self._block()))

    def rename(self, label: str) -> None:
        subprocess.run(
            ["rex", "block", "rename", f"block:{self._block()}", label],
            check=True,
            env=subprocess_env(),
            capture_output=True,
        )
