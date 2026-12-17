"""`bus.server`: the bus servers a host runs, its leaf and, on the always-on host, the hub."""

from __future__ import annotations

from tau.contracts.bus_server import BusServer, ServerSettings
from tau.domain.bus import plan_server


def render(role: str, settings: ServerSettings, *, bus_server: BusServer) -> str:
    """The config file for this host's `role` server (`hub` or `leaf`), planned from `settings`."""
    return bus_server.config(plan_server(role, settings))
