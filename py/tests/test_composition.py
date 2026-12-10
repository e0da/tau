"""The composition root reads the bus's settings from config and refuses unbounded streams."""

import pytest

from tau import composition
from tau.adapters import env


@pytest.mark.parametrize("bound", ["TAU_BUS_MAX_BYTES", "TAU_BUS_MAX_MSGS"])
def test_bus_settings_refuse_a_stream_without_a_positive_bound(bound: str) -> None:
    with (
        env.scope({"TAU_BUS_DOMAIN": "t1", bound: "0"}),
        pytest.raises(ValueError, match="must be > 0"),
    ):
        composition.bus_settings()


def test_bus_settings_carry_the_configured_bounds() -> None:
    with env.scope({"TAU_BUS_DOMAIN": "t1", "TAU_BUS_MAX_BYTES": "5", "TAU_BUS_MAX_MSGS": "7"}):
        settings = composition.bus_settings()
    assert (settings.domain, settings.max_bytes, settings.max_msgs) == ("t1", 5, 7)
