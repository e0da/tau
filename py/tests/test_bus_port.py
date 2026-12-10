"""The NATS driver satisfies the bus port (TEP-0004): basedpyright checks `_as_bus` structurally."""

import inspect

from tau.adapters.bus.nats import NatsBus
from tau.contracts.bus import Bus


def _as_bus(driver: NatsBus) -> Bus:
    return driver


def test_the_nats_driver_has_every_bus_method_as_a_coroutine() -> None:
    methods = inspect.getmembers(Bus, inspect.iscoroutinefunction)
    assert _as_bus
    assert methods
    for name, _ in methods:
        assert inspect.iscoroutinefunction(getattr(NatsBus, name)), name
