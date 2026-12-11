"""TEP-0004's architecture rules, as pure functions over the exported registry.

`breaks` judges the direct imports inside one root package; `problems` judges what the import
graph can't see: the layout. Each reads only what it is given (TEP-0010, "One check, every repo").
"""

import ast
import dataclasses
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast


@dataclass(frozen=True)
class Break:
    importer: str
    imported: str
    reason: str


def _within(module: str, package: str) -> bool:
    return module == package or module.startswith(f"{package}.")


@dataclass(frozen=True)
class Model:
    root: str
    may_import: Mapping[str, frozenset[str]]
    drivers: str
    owners: Mapping[str, str]
    programs: Mapping[str, str]

    def layer(self, module: str) -> str | None:
        parts = module.split(".")
        return (
            parts[1]
            if parts[0] == self.root and parts[1:2] and parts[1] in self.may_import
            else None
        )

    def port(self, module: str) -> str | None:
        parts = module.split(".")
        return ".".join(parts[:3]) if self.layer(module) == self.drivers and parts[2:] else None

    def program(self, module: str) -> str | None:
        return next((name for m, name in self.programs.items() if _within(module, m)), None)


def load(registry: Mapping[str, Any], root: str) -> Model:
    """The model of one root package, from the exported registry."""
    layers = cast("dict[str, dict[str, list[str]]]", registry["layers"])
    ports = cast("dict[str, dict[str, dict[str, dict[str, list[str]]]]]", registry["ports"])
    programs = cast("dict[str, dict[str, str]]", registry["programs"])
    driver = cast("dict[str, str]", registry["paths"])["driver"]
    return Model(
        root=root,
        may_import={
            **{layer: frozenset(entry["may_import"]) for layer, entry in layers.items()},
            # `testing` sits outside the layers, and no layer's may_import names it
            "testing": frozenset(cast("dict[str, list[str]]", registry["testing"])["may_import"]),
        },
        drivers=driver.split("/")[0],
        owners={
            library: f"{root}."
            + driver.format(port=port, driver=name).removesuffix(".py").replace("/", ".")
            for port, entry in ports.items()
            for name, owned in entry["drivers"].items()
            for library in owned["owns"]
        },
        programs={
            entry["entrypoint"].split(":")[0]: name
            for name, entry in programs.items()
            if entry["entrypoint"].startswith(f"{root}.")
        },
    )


def _layers(model: Model, importer: str, imported: str) -> str | None:
    source, target = model.layer(importer), model.layer(imported)
    if source and target and target != source and target not in model.may_import[source]:
        return f"{source} may not import {target}"
    return None


def _unlayered(model: Model, importer: str, imported: str) -> str | None:
    if not _within(imported, model.root):
        return None
    loose = next((m for m in (importer, imported) if model.layer(m) is None), None)
    return f"{loose} is in no layer" if loose else None


def _owned(model: Model, importer: str, imported: str) -> str | None:
    owner = model.owners.get(imported)
    return f"{imported} is owned by {owner}" if owner and not _within(importer, owner) else None


def _ports(model: Model, importer: str, imported: str) -> str | None:
    if not model.layer(importer) == model.layer(imported) == model.drivers:
        return None
    source, target = model.port(importer) or importer, model.port(imported) or imported
    return f"{source} may not import {target}" if source != target else None


def _programs(model: Model, importer: str, imported: str) -> str | None:
    target = model.program(imported)
    if target and model.program(importer) != target:
        return f"program {target} is imported only from within it"
    return None


RULES: tuple[Callable[[Model, str, str], str | None], ...] = (
    _layers,
    _unlayered,
    _owned,
    _ports,
    _programs,
)


def breaks(model: Model, imports: Mapping[str, Iterable[str]]) -> list[Break]:
    """Every direct import inside the root package that the model forbids, given each module's
    direct imports."""
    return [
        Break(importer, imported, reason)
        for importer in sorted(m for m in imports if _within(m, model.root))
        for imported in sorted(imports[importer])
        for rule in RULES
        if (reason := rule(model, importer, imported))
    ]


Ports = dict[str, dict[str, dict[str, dict[str, list[str]]]]]
Paths = dict[str, str]
Sources = Mapping[str, str]  # each module's source, by its path relative to the package


def camel(identifier: str) -> str:
    return "".join(part.capitalize() for part in identifier.split("_"))


def _classes(sources: Sources, path: str) -> dict[str, ast.ClassDef]:
    if path not in sources:
        return {}
    tree = ast.parse(sources[path])
    return {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}


def _is_protocol(node: ast.ClassDef) -> bool:
    return any(
        (isinstance(base, ast.Name) and base.id == "Protocol")
        or (isinstance(base, ast.Attribute) and base.attr == "Protocol")
        for base in node.bases
    )


def _port_paths(ports: Ports, paths: Paths, sources: Sources) -> Iterator[str]:
    for port, entry in ports.items():
        name = camel(port)
        at = {thing: path.format(port=port, driver="{driver}") for thing, path in paths.items()}
        protocol = _classes(sources, at["port"]).get(name)
        if protocol is None or not _is_protocol(protocol):
            yield f"{at['port']}: port {port} has no Protocol {name}"
        if f"Fake{name}" not in _classes(sources, at["fake"]):
            yield f"{at['fake']}: port {port} has no Fake{name}"
        if at["suite"] not in sources:
            yield f"{at['suite']}: port {port} has no conformance suite"
        for driver in entry["drivers"]:
            cls = f"{camel(driver)}{name}"
            path = at["driver"].format(driver=driver)
            if cls not in _classes(sources, path):
                yield f"{path}: driver {port}/{driver} has no {cls}"


def _modules(sources: Sources, under: str = "") -> list[str]:
    prefix = f"{under}/" if under else ""
    return sorted(path for path in sources if path.startswith(prefix))


def _drivers(ports: Ports, paths: Paths, sources: Sources) -> Iterator[str]:
    layer = paths["driver"].split("/")[0]
    allowed = {f"{layer}/__init__.py"} | {
        path
        for port, entry in ports.items()
        for path in (
            paths["driver"].format(port=port, driver="__init__"),
            *(paths["driver"].format(port=port, driver=driver) for driver in entry["drivers"]),
        )
    }
    for module in _modules(sources, layer):
        if module not in allowed:
            yield f"{module}: not a registered driver"


def _layered(registry: Mapping[str, Any], ports: Ports, sources: Sources) -> Iterator[str]:
    homes = {*cast("dict[str, object]", registry["layers"]), "testing"}
    data = {
        f"{directory}/__init__.py"
        for entry in ports.values()
        for driver in entry["drivers"].values()
        for directory in driver["data"]
    }
    for module in _modules(sources):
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


def _actions(source: str) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    """An app module's actions: its public top-level functions."""
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and not node.name.startswith(
            "_"
        ):
            yield node


def _keyword_only(ports: Ports, paths: Paths, sources: Sources) -> Iterator[str]:
    classes = {camel(port): port for port in ports}
    for module in _modules(sources, paths["actions"]):
        for action in _actions(sources[module]):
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


def problems(registry: Mapping[str, Any], sources: Sources) -> list[str]:
    """Every layout problem in one package, given each module's source by its path relative to the
    package, against the exported registry."""
    ports = cast("Ports", registry["ports"])
    paths = cast("Paths", registry["paths"])
    return [
        *_port_paths(ports, paths, sources),
        *_drivers(ports, paths, sources),
        *_layered(registry, ports, sources),
        *_keyword_only(ports, paths, sources),
    ]


@dataclass(frozen=True)
class Counts:
    """One checkout's two TEP-0004 counts."""

    contract: int
    layout: int

    @property
    def clean(self) -> bool:
        return self.contract == 0 and self.layout == 0


NAMES = {"contract": "Contract breaks", "layout": "Layout problems"}


def report(head: Counts, base: Counts | None) -> tuple[str, list[str]]:
    """A Markdown table of both counts against the base, and a warning for each that rose."""
    rows = [
        "### TEP-0004 burn-down",
        "",
        "Counts only: the check gates once both counts reach zero.",
        "",
        "| Count | This change | Base | Change |",
        "| --- | ---: | ---: | ---: |",
    ]
    warnings: list[str] = []
    for field, name in NAMES.items():
        now = getattr(head, field)
        if base is None:
            rows.append(f"| {name} | {now} | not measured |  |")
            continue
        then = getattr(base, field)
        change = f"{now - then:+d}" if now != then else "0"
        rows.append(f"| {name} | {now} | {then} | {change} |")
        if now > then:
            warnings.append(
                f"::warning title=TEP-0004 burn-down::{name.lower()} rose from {then} to {now}"
            )
    return "\n".join(rows) + "\n", warnings


@dataclass(frozen=True)
class Contribution:
    """One repo's part of the architecture model, in chain order (TEP-0010 rollout step 3).

    `registry` holds the entries it adds to each part of the model (`ports`, `programs`, `layers`,
    `roots`, `paths`, ...), every part a registry of named entries. `overrides` names each entry
    of a repo beneath that it replaces, with a reason, by `<part>.<name>`.
    `locks` names its own entries that no repo above may override.
    """

    namespace: str
    registry: Mapping[str, Mapping[str, Any]]
    overrides: Mapping[str, str] = dataclasses.field(default_factory=dict[str, str])
    locks: frozenset[str] = frozenset()


class ChainConflict(ValueError):
    """Two repos in a chain contribute one entry without a declared override, or one overrides a
    locked entry. It names both."""


def _check_overrides(
    repo: Contribution, provided: set[str], owner: Mapping[str, str], locked: Mapping[str, str]
) -> None:
    for at, reason in sorted(repo.overrides.items()):
        if not reason.strip():
            raise ChainConflict(f"{repo.namespace} overrides {at} without a reason")
        if at not in owner:
            raise ChainConflict(f"{repo.namespace} overrides {at}, which nothing beneath has")
        if at not in provided:
            raise ChainConflict(f"{repo.namespace} overrides {at} but gives no entry for it")
        if at in locked:
            raise ChainConflict(f"{repo.namespace} overrides {at}, locked by {locked[at]}")
    for at in sorted(provided):
        if at in owner and at not in repo.overrides:
            raise ChainConflict(f"{at} is contributed by {owner[at]} and {repo.namespace}")


def merge(chain: Sequence[Contribution]) -> dict[str, dict[str, Any]]:
    """The model in force at the top of `chain`, base first. Every part is a registry of named
    entries: each repo adds entries, replaces one beneath only by a declared override with a
    reason, and can never replace a locked one. Anything else is refused, naming both repos."""
    merged: dict[str, dict[str, Any]] = {}
    owner: dict[str, str] = {}
    locked: dict[str, str] = {}
    for repo in chain:
        entries = [(k, n, e) for k, part in repo.registry.items() for n, e in part.items()]
        _check_overrides(repo, {f"{k}.{n}" for k, n, _ in entries}, owner, locked)
        for key, name, entry in entries:
            merged.setdefault(key, {})[name] = entry
            owner[f"{key}.{name}"] = repo.namespace
        for at in repo.locks:
            locked.setdefault(at, repo.namespace)
    return {key: dict(sorted(part.items())) for key, part in sorted(merged.items())}
