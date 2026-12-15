"""The bus server port's conformance suite, run against the NATS driver and the fake."""

from __future__ import annotations

from tau.adapters.bus_server.nats import NatsBusServer
from tau.contracts.bus_server import BusServer
from tau.testing.conformance.bus_server import BusServerConformance
from tau.testing.fakes.bus_server import FakeBusServer


class TestNatsBusServer(BusServerConformance):
    def open(self) -> BusServer:
        return NatsBusServer()


class TestFakeBusServer(BusServerConformance):
    def open(self) -> BusServer:
        return FakeBusServer()
