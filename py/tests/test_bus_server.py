"""The bus servers a host runs (`bus.server.render`): the plan's invariants and a real hub+leaf."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tau.adapters.bus_server.nats import NatsBusServer
from tau.contracts.bus_server import ServerPlan, ServerSettings
from tau.domain.bus import plan_server

STORE = Path("/var/tau/bus")
NAMES = st.from_regex(r"[a-z0-9][a-z0-9-]{0,20}", fullmatch=True)


BASE = ServerSettings(
    domain="leaf-a",
    hub_domain="hub",
    url="nats://127.0.0.1:4222",
    hub_url="nats-leaf://hub.example:7422",
    hub_leaf_listen="0.0.0.0:7422",
    store_dir=STORE,
)


def _plan(role: str, **overrides: str) -> ServerPlan:
    return plan_server(role, replace(BASE, **overrides))


@given(domain=NAMES, hub_domain=NAMES)
def test_a_leaf_is_named_for_its_domain_and_keeps_its_own_store(
    domain: str, hub_domain: str
) -> None:
    if domain == hub_domain:
        with pytest.raises(ValueError, match="differ"):
            _plan("leaf", domain=domain, hub_domain=hub_domain)
        return
    leaf = _plan("leaf", domain=domain, hub_domain=hub_domain)
    hub = _plan("hub", domain=domain, hub_domain=hub_domain)
    assert (leaf.name, hub.name) == (domain, hub_domain)
    assert leaf.store_dir != hub.store_dir
    assert {leaf.store_dir.parent, hub.store_dir.parent} == {STORE}


def test_a_leaf_listens_where_clients_connect_and_dials_the_hub() -> None:
    leaf = _plan("leaf", url="nats://127.0.0.1:4300")
    assert (leaf.listen, leaf.hub_url, leaf.leaf_listen) == (
        "127.0.0.1:4300",
        "nats-leaf://hub.example:7422",
        None,
    )


def test_a_hub_takes_leaves_and_keeps_its_client_port_on_loopback() -> None:
    hub = _plan("hub", domain="")
    assert (hub.listen, hub.leaf_listen, hub.hub_url) == ("127.0.0.1:-1", "0.0.0.0:7422", None)


@pytest.mark.parametrize(
    ("role", "overrides", "match"),
    [
        ("leaf", {"domain": ""}, "bus.domain"),
        ("leaf", {"domain": "Leaf-A"}, "bus.domain"),
        ("hub", {"hub_domain": "hub.x"}, "bus.hub_domain"),
        ("leaf", {"url": "tls://127.0.0.1:4222"}, "bus.url"),
        ("leaf", {"url": "nats://127.0.0.1"}, "bus.url"),
        ("leaf", {"hub_url": "nats://hub:7422"}, "bus.hub_url"),
        ("hub", {"hub_leaf_listen": "7422"}, "bus.hub_leaf_listen"),
        ("router", {}, "role"),
    ],
)
def test_a_plan_refuses_settings_no_server_could_run(
    role: str, overrides: dict[str, str], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        _plan(role, **overrides)


@pytest.mark.parametrize("role", ["hub", "leaf"])
@pytest.mark.parametrize("domain", ["123", "leaf-a"])
def test_nats_server_accepts_every_rendered_config(tmp_path: Path, role: str, domain: str) -> None:
    """A name the plan accepts must load, even one NATS config would read as a number."""
    conf = tmp_path / f"{role}.conf"
    plan = plan_server(role, replace(BASE, domain=domain, hub_domain="7", store_dir=tmp_path))
    conf.write_text(NatsBusServer().config(plan))
    nats_server = shutil.which("nats-server")
    assert nats_server is not None
    result = subprocess.run([nats_server, "-t", "-c", str(conf)], capture_output=True, check=False)
    assert result.returncode == 0, result.stderr.decode()
