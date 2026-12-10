"""`mail.hook.run`: one harness hook call, answered from the mailbox."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from tau.app.mail import CODECS, LISTENER_FRESH, drain, get
from tau.domain.mail import hook_decision


def run(agent: str, harness: str, raw: str, *, root: Path | None = None) -> str:
    """Answer one harness hook call: inject unread mail, and gate going idle."""
    codec = CODECS[harness]
    call = codec.parse(raw)
    beat = get(root).heartbeats().get(agent)
    armed = beat is not None and datetime.now(tz=UTC) - beat <= LISTENER_FRESH
    unread = () if call.passthrough else drain(agent, root=root)
    decision = hook_decision(
        call.event,
        unread,
        listener_armed=armed,
        continuing=call.continuing,
        passthrough=call.passthrough,
    )
    return codec.render(call.event, decision)
