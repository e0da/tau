"""The layout checks of TEP-0004 "The check": what the import graph alone can't see.

Each check reads the exported architecture registry and one package directory, and returns
`path: reason` problems relative to that directory.
"""

import ast
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, cast

Ports = dict[str, dict[str, dict[str, dict[str, list[str]]]]]


def _camel(identifier: str) -> str:
    return "".join(part.capitalize() for part in identifier.split("_"))


def _classes(path: Path) -> dict[str, ast.ClassDef]:
    if not path.is_file():
        return {}
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}


def _is_protocol(node: ast.ClassDef) -> bool:
    return any(
        (isinstance(base, ast.Name) and base.id == "Protocol")
        or (isinstance(base, ast.Attribute) and base.attr == "Protocol")
        for base in node.bases
    )


def _port_paths(ports: Ports, package: Path) -> Iterator[str]:
    for port, entry in ports.items():
        name = _camel(port)
        protocol = _classes(package / "contracts" / f"{port}.py").get(name)
        if protocol is None or not _is_protocol(protocol):
            yield f"contracts/{port}.py: port {port} has no Protocol {name}"
        if f"Fake{name}" not in _classes(package / "testing" / "fakes" / f"{port}.py"):
            yield f"testing/fakes/{port}.py: port {port} has no Fake{name}"
        if not (package / "testing" / "contracts" / f"{port}.py").is_file():
            yield f"testing/contracts/{port}.py: port {port} has no contract suite"
        for driver in entry["drivers"]:
            cls = f"{_camel(driver)}{name}"
            if cls not in _classes(package / "adapters" / port / f"{driver}.py"):
                yield f"adapters/{port}/{driver}.py: driver {port}/{driver} has no {cls}"


def _modules(package: Path, under: str = "") -> list[str]:
    return sorted(path.relative_to(package).as_posix() for path in (package / under).rglob("*.py"))


def _drivers(ports: Ports, package: Path) -> Iterator[str]:
    allowed = {"adapters/__init__.py"} | {
        path
        for port, entry in ports.items()
        for path in (
            f"adapters/{port}/__init__.py",
            *(f"adapters/{port}/{driver}.py" for driver in entry["drivers"]),
        )
    }
    for module in _modules(package, "adapters"):
        if module not in allowed:
            yield f"{module}: not a registered driver"


def _layered(registry: Mapping[str, Any], ports: Ports, package: Path) -> Iterator[str]:
    homes = {*cast("dict[str, object]", registry["layers"]), "testing"}
    data = {
        f"{directory}/__init__.py"
        for entry in ports.values()
        for driver in entry["drivers"].values()
        for directory in driver["data"]
    }
    for module in _modules(package):
        top = module.split("/")[0].removesuffix(".py")
        if module != "__init__.py" and top not in homes and module not in data:
            yield f"{module}: in no layer"


def _names(annotation: ast.expr) -> Iterator[str]:
    for node in ast.walk(annotation):
        match node:
            case ast.Name(id=name) | ast.Attribute(attr=name):
                yield name
            case ast.Constant(value=str(text)):
                yield from _names(ast.parse(text, mode="eval").body)
            case _:
                pass


def _functions(package: Path, module: str) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    for node in ast.walk(ast.parse((package / module).read_text(encoding="utf-8"))):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            yield node


def _keyword_only(ports: Ports, package: Path) -> Iterator[str]:
    classes = {_camel(port): port for port in ports}
    for module in _modules(package, "app"):
        for function in _functions(package, module):
            positional = [*function.args.posonlyargs, *function.args.args]
            annotations = [arg.annotation for arg in positional if arg.annotation]
            found = {classes[n] for a in annotations for n in _names(a) if n in classes}
            for port in sorted(found):
                yield f"{module}:{function.lineno}: {function.name} takes port {port} positionally"


def problems(registry: Mapping[str, Any], package: Path) -> list[str]:
    """Every layout problem in one package directory, against the exported registry."""
    ports = cast("Ports", registry["ports"])
    return [
        *_port_paths(ports, package),
        *_drivers(ports, package),
        *_layered(registry, ports, package),
        *_keyword_only(ports, package),
    ]
