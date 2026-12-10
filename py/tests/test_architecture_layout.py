"""The layout checks TEP-0004 lists under "The check": what imports alone can't see."""

from pathlib import Path
from typing import Any

import pytest

from tau_dev.layout import problems

REGISTRY: dict[str, Any] = {
    "layers": {
        layer: {"rank": 0, "may_import": []}
        for layer in ("contracts", "domain", "app", "adapters", "composition", "entrypoints")
    },
    "testing": {"may_import": ["contracts"]},
    "paths": {
        "port": "contracts/{port}.py",
        "driver": "adapters/{port}/{driver}.py",
        "fake": "testing/fakes/{port}.py",
        "suite": "testing/conformance/{port}.py",
        "actions": "app",
    },
    "ports": {
        "bus": {"drivers": {"nats": {"owns": ["nats"], "uses": [], "data": []}}},
        "mail_store": {"drivers": {"fs": {"owns": [], "uses": [], "data": ["templates"]}}},
    },
}

TREE = {
    "__init__.py": "",
    "composition.py": "",
    "contracts/__init__.py": "",
    "contracts/bus.py": "from typing import Protocol\nclass Bus(Protocol): ...\n",
    "contracts/mail_store.py": "import typing\nclass MailStore(typing.Protocol): ...\n",
    "domain/bus.py": "",
    "app/bus/message.py": (
        "from x.contracts.bus import Bus\ndef publish(subject: str, *, bus: Bus) -> None: ...\n"
    ),
    "adapters/__init__.py": "",
    "adapters/bus/__init__.py": "",
    "adapters/bus/nats.py": "class NatsBus: ...\n",
    "adapters/mail_store/fs.py": "class FsMailStore: ...\n",
    "entrypoints/cli.py": "",
    "testing/fakes/bus.py": "class FakeBus: ...\n",
    "testing/fakes/mail_store.py": "class FakeMailStore: ...\n",
    "testing/conformance/bus.py": "",
    "testing/conformance/mail_store.py": "",
    "templates/__init__.py": "",
}


def _package(tmp_path: Path, tree: dict[str, str | None]) -> Path:
    package = tmp_path / "x"
    for name, text in {**TREE, **tree}.items():
        if text is not None:
            (package / name).parent.mkdir(parents=True, exist_ok=True)
            (package / name).write_text(text, encoding="utf-8")
    return package


def test_a_package_at_its_derived_paths_has_no_problems(tmp_path: Path) -> None:
    assert problems(REGISTRY, _package(tmp_path, {})) == []


def test_every_path_is_read_from_the_model(tmp_path: Path) -> None:
    """Moving a folder is one edit to the model: the checks keep no folder name of their own."""
    moved = {
        "adapters/": "outbound/",
        "testing/fakes/": "testing/doubles/",
        "testing/conformance/": "testing/suites/",
        "app/": "actions/",
    }

    def move(text: str) -> str:
        for old, new in moved.items():
            text = text.replace(old, new)
        return text

    layers = {move(f"{layer}/").rstrip("/"): entry for layer, entry in REGISTRY["layers"].items()}
    paths = {thing: move(path + "/").rstrip("/") for thing, path in REGISTRY["paths"].items()}
    registry = {**REGISTRY, "layers": layers, "paths": paths}
    package = _package(tmp_path / "moved", {})
    for path in sorted(package.rglob("*.py")):
        target = package / move(path.relative_to(package).as_posix())
        target.parent.mkdir(parents=True, exist_ok=True)
        path.rename(target)
    assert problems(registry, package) == []
    assert problems(REGISTRY, package)


@pytest.mark.parametrize(
    ("tree", "problem"),
    [
        ({"contracts/bus.py": None}, "contracts/bus.py: port bus has no Protocol Bus"),
        (
            {"contracts/bus.py": "class Bus: ...\n"},
            "contracts/bus.py: port bus has no Protocol Bus",
        ),
        ({"testing/fakes/bus.py": None}, "testing/fakes/bus.py: port bus has no FakeBus"),
        (
            {"testing/conformance/bus.py": None},
            "testing/conformance/bus.py: port bus has no conformance suite",
        ),
        (
            {"adapters/bus/nats.py": "class Nats: ...\n"},
            "adapters/bus/nats.py: driver bus/nats has no NatsBus",
        ),
    ],
)
def test_every_port_has_its_protocol_fake_suite_and_drivers(
    tmp_path: Path, tree: dict[str, str | None], problem: str
) -> None:
    assert problems(REGISTRY, _package(tmp_path, tree)) == [problem]


@pytest.mark.parametrize(
    "name", ["adapters/bus_nats.py", "adapters/bus/grpc.py", "adapters/calendar/__init__.py"]
)
def test_every_adapter_module_is_a_registered_driver(tmp_path: Path, name: str) -> None:
    assert problems(REGISTRY, _package(tmp_path, {name: ""})) == [
        f"{name}: not a registered driver"
    ]


@pytest.mark.parametrize("name", ["helper.py", "control/socket.py", "templates/render.py"])
def test_every_module_is_in_a_layer(tmp_path: Path, name: str) -> None:
    assert problems(REGISTRY, _package(tmp_path, {name: ""})) == [f"{name}: in no layer"]


@pytest.mark.parametrize(
    "signature",
    [
        "def publish(bus: Bus) -> None: ...",
        "def publish(subject: str, bus: 'Bus') -> None: ...",
        "def publish(bus: contracts.bus.Bus, /) -> None: ...",
        "async def publish(bus: Bus | None) -> None: ...",
        "def publish(*buses: Bus) -> None: ...",
        "def publish(bus: Annotated[Bus, 'the bus']) -> None: ...",
    ],
)
def test_an_actions_port_parameters_are_keyword_only(tmp_path: Path, signature: str) -> None:
    tree: dict[str, str | None] = {
        "app/bus/message.py": f"from x.contracts.bus import Bus\n{signature}\n"
    }
    assert problems(REGISTRY, _package(tmp_path, tree)) == [
        "app/bus/message.py:2: publish takes port bus positionally"
    ]


@pytest.mark.parametrize(
    "body",
    [
        "def publish(mode: Literal['dry-run'], *, bus: Bus) -> None: ...",
        "def publish(name: Literal['Bus']) -> None: ...",
        "def publish(note: Annotated[str, 'must be > 0']) -> None: ...",
        "def _publish(bus: Bus) -> None: ...",
        "def publish(*, bus: Bus) -> None:\n    def go(bus: Bus) -> None: ...",
        "class Publisher:\n    def publish(self, bus: Bus) -> None: ...",
    ],
)
def test_only_an_actions_own_port_parameters_are_judged(tmp_path: Path, body: str) -> None:
    """Literals, annotation metadata, private helpers, closures and methods are not actions."""
    tree: dict[str, str | None] = {
        "app/bus/message.py": f"from x.contracts.bus import Bus\n{body}\n"
    }
    assert problems(REGISTRY, _package(tmp_path, tree)) == []
