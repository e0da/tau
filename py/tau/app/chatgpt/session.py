"""`chatgpt.session`: an authenticated ChatGPT browser session."""

from __future__ import annotations

from tau.adapters.cdp import BrowserSession, CdpClient, resolve_page_ws_url
from tau.adapters.chatgpt_cdp import ensure_authenticated
from tau.contracts.chatgpt import SessionConfig


def login(session: SessionConfig | None = None) -> bool:
    """Open or attach to Chrome and verify an authenticated ChatGPT session."""
    cfg = session or SessionConfig()
    with (
        BrowserSession(
            cdp_url=cfg.cdp_url, chrome_path=cfg.chrome_path, profile_dir=cfg.profile_dir
        ) as browser,
        CdpClient(resolve_page_ws_url(browser.cdp_url)) as cdp,
    ):
        ensure_authenticated(cdp, interactive=cfg.interactive)
    return True
