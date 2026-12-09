"""Resource-oriented authentication actions (`auth.login`)."""

from __future__ import annotations

from tau.contracts.chatgpt import ChatGptClient, SessionConfig


def login(session: SessionConfig | None = None, *, client: ChatGptClient) -> bool:
    """Open or attach to Chrome and verify an authenticated ChatGPT session."""
    return client.login(session or SessionConfig())
