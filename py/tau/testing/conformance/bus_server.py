"""The bus server port's conformance suite (TEP-0004): every driver and `FakeBusServer` pass it.

Subclass `BusServerConformance` as `Test<Driver>BusServer`; `open()` returns the driver.
"""

from __future__ import annotations

from pathlib import PurePosixPath

from tau.contracts.bus_server import BusServer, ServerPlan

HUB = ServerPlan("hub", "hub", "127.0.0.1:-1", PurePosixPath("/s/hub"), "0.0.0.0:7422", None)
LEAF = ServerPlan(
    "leaf", "leaf-a", "127.0.0.1:4222", PurePosixPath("/s/leaf-a"), None, "nats-leaf://hub:7422"
)


class BusServerConformance:
    def open(self) -> BusServer:
        raise NotImplementedError

    def test_a_config_names_the_server_and_its_store(self) -> None:
        for plan in (HUB, LEAF):
            config = self.open().config(plan)
            assert plan.name in config
            assert str(plan.store_dir) in config

    def test_a_leaf_config_dials_the_hub_and_a_hub_config_takes_leaves(self) -> None:
        assert LEAF.hub_url is not None and LEAF.hub_url in self.open().config(LEAF)
        assert HUB.leaf_listen is not None and HUB.leaf_listen in self.open().config(HUB)

    def test_the_same_plan_renders_the_same_bytes(self) -> None:
        """Desired state is applied repeatedly; an unchanged plan must not show as drift."""
        assert self.open().config(LEAF) == self.open().config(LEAF)
