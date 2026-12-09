"""Composition root: wires concrete adapters to contract ports for entrypoints."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from pathlib import Path

from tau.adapters.bus_nats import BusSettings, connect
from tau.adapters.chatgpt_bundle import FsBundleStore
from tau.adapters.chatgpt_cdp import CdpChatGptClient
from tau.adapters.config import config
from tau.adapters.docs_fs import FsDocsStore
from tau.adapters.gh_telemetry import GhTelemetryPort
from tau.adapters.git_release import GitReleasePort
from tau.adapters.mail_antigravity import AntigravityCodec
from tau.adapters.mail_claude import ClaudeCodec
from tau.adapters.mail_fs import FsMailbox
from tau.adapters.release_build import ReleaseBuildPort
from tau.adapters.terminal_rex import RexTerminal
from tau.contracts.bus import BusError, BusPort, BusSession
from tau.contracts.chatgpt import BundleStore, ChatGptClient
from tau.contracts.ci import TelemetryPort
from tau.contracts.docs import DocsStore
from tau.contracts.mail import HookCodec, Mailbox
from tau.contracts.release import ReleaseBuild, ReleaseGit
from tau.contracts.terminal import Terminal
from tau.domain.bus import Envelope

MAIL_CODECS: dict[str, HookCodec] = {
    "antigravity": AntigravityCodec(),
    "claude": ClaudeCodec(),
}


def bus_settings() -> BusSettings:
    """Build NATS bus settings from typed config."""
    domain = config.get("bus.domain")
    if not domain:
        raise BusError("bus.domain is not set (TAU_BUS_DOMAIN): this machine's NATS leaf domain")
    return BusSettings(
        url=config.get("bus.url"),
        user=config.get("bus.user"),
        password=config.get("bus.password"),
        domain=domain,
        hub_domain=config.get("bus.hub_domain"),
        max_bytes=int(config.get("bus.max_bytes")),
        max_msgs=int(config.get("bus.max_msgs")),
    )


class _NatsBusPort:
    def connect(self) -> AbstractAsyncContextManager[BusSession[Envelope]]:
        return connect(bus_settings())


def bus_port() -> BusPort[Envelope]:
    """Build the NATS-backed BusPort."""
    return _NatsBusPort()


def terminal() -> Terminal:
    """Build the Rex-backed Terminal port."""
    return RexTerminal()


def mail_box(root: Path | None = None) -> Mailbox:
    """Build the filesystem-backed Mailbox port."""
    return FsMailbox(root if root is not None else config.get("paths.data_dir") / "mail")


def mail_codec(harness: str) -> HookCodec:
    """Resolve the HookCodec port for a harness name."""
    return MAIL_CODECS[harness]


def release_git() -> ReleaseGit:
    """Build the git-backed ReleaseGit port."""
    return GitReleasePort()


def release_builder() -> ReleaseBuild:
    """Build the ReleaseBuild port."""
    return ReleaseBuildPort()


def ci_telemetry() -> TelemetryPort:
    """Build the GitHub CLI-backed TelemetryPort."""
    return GhTelemetryPort()


def docs_store() -> DocsStore:
    """Build the filesystem/CUE-backed DocsStore port."""
    return FsDocsStore()


def chatgpt_client() -> ChatGptClient:
    """Build the CDP-backed ChatGptClient port."""
    return CdpChatGptClient()


def bundle_store() -> BundleStore:
    """Build the filesystem-backed BundleStore port."""
    return FsBundleStore()
