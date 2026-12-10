"""`bus.connection`: this machine's way onto the bus (URL, user, leaf domain)."""

from __future__ import annotations

from tau.adapters.bus.nats import BusSettings
from tau.adapters.config import config
from tau.contracts.bus import BusError


def get() -> BusSettings:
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
