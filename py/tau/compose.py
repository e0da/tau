"""Composition root: wires concrete adapters to contract ports for entrypoints."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager

from tau.adapters.bus_nats import BusSettings, connect
from tau.adapters.config import config
from tau.adapters.terminal_rex import RexTerminal
from tau.contracts.bus import BusError, BusPort, BusSession
from tau.contracts.terminal import Terminal
from tau.domain.bus import Envelope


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
