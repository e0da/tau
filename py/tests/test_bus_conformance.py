"""The bus conformance suite (TEP-0004), run against the NATS driver and `FakeBus`."""

from collections.abc import AsyncGenerator
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import pytest

from tau import composition
from tau.contracts.bus import Bus
from tau.testing.conformance.bus import BusConformance
from tau.testing.fakes.bus import FakeBus


def _as_bus(fake: FakeBus) -> Bus:
    return fake


class TestNatsBus(BusConformance):
    @pytest.fixture(autouse=True)
    def _leaf(self, leaf: str) -> None:
        del leaf

    def open(self) -> AbstractAsyncContextManager[Bus]:
        return composition.bus()


class TestFakeBus(BusConformance):
    def open(self) -> AbstractAsyncContextManager[Bus]:
        @asynccontextmanager
        async def fresh() -> AsyncGenerator[Bus]:
            yield _as_bus(FakeBus())

        return fresh()
