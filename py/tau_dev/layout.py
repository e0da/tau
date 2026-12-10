"""The layout checks of TEP-0004 "The check": what the import graph alone can't see.

Each check reads the exported architecture registry and one package directory, and returns
`path: reason` problems relative to that directory.
"""

import ast
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, cast

Ports = dict[str, dict[str, dict[str, dict[str, list[str]]]]]


def camel(identifier: str) -> str:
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
        name = camel(port)
        protocol = _classes(package / "contracts" / f"{port}.py").get(name)
        if protocol is None or not _is_protocol(protocol):
            yield f"contracts/{port}.py: port {port} has no Protocol {name}"
        if f"Fake{name}" not in _classes(package / "testing" / "fakes" / f"{port}.py"):
            yield f"testing/fakes/{port}.py: port {port} has no Fake{name}"
        if not (package / "testing" / "conformance" / f"{port}.py").is_file():
            yield f"testing/conformance/{port}.py: port {port} has no conformance suite"
        for driver in entry["drivers"]:
            cls = f"{camel(driver)}{name}"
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


def _head(node: ast.expr) -> str | None:
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
        case _:
            return None


def type_names(annotation: ast.expr) -> Iterator[str]:
    """The type names an annotation refers to: never a Literal's values or Annotated's metadata."""
    match annotation:
        case ast.Name() | ast.Attribute():
            yield from filter(None, [_head(annotation)])
        case ast.Constant(value=str(text)):
            yield from type_names(ast.parse(text, mode="eval").body)
        case ast.BinOp(left=left, right=right):
            yield from (*type_names(left), *type_names(right))
        case ast.Subscript(value=value, slice=index) if _head(value) == "Annotated":
            yield from type_names(index.elts[0] if isinstance(index, ast.Tuple) else index)
        case ast.Subscript(value=value, slice=index) if _head(value) != "Literal":
            yield from (*type_names(value), *type_names(index))
        case ast.Tuple(elts=elements):
            for element in elements:
                yield from type_names(element)
        case _:
            pass


def _actions(package: Path, module: str) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    """An app module's actions: its public top-level functions."""
    for node in ast.parse((package / module).read_text(encoding="utf-8")).body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and not node.name.startswith(
            "_"
        ):
            yield node


def _keyword_only(ports: Ports, package: Path) -> Iterator[str]:
    classes = {camel(port): port for port in ports}
    for module in _modules(package, "app"):
        for action in _actions(package, module):
            arguments = action.args
            positional = [
                *arguments.posonlyargs,
                *arguments.args,
                *filter(None, [arguments.vararg]),
            ]
            annotations = [arg.annotation for arg in positional if arg.annotation]
            found = {classes[n] for a in annotations for n in type_names(a) if n in classes}
            for port in sorted(found):
                yield f"{module}:{action.lineno}: {action.name} takes port {port} positionally"


def problems(registry: Mapping[str, Any], package: Path) -> list[str]:
    """Every layout problem in one package directory, against the exported registry."""
    ports = cast("Ports", registry["ports"])
    return [
        *_port_paths(ports, package),
        *_drivers(ports, package),
        *_layered(registry, ports, package),
        *_keyword_only(ports, package),
    ]
