"""Render `composition/actions.py`: every action in app/, bound to the composition root (TEP-0004).

An action takes its ports as keyword-only parameters typed by their Protocols, imported from
`<root>.contracts.<port>`. Its bound form drops them and asks the composition root's provider for
each port, the function named for it: an async context manager is entered around the action, any
other provider is called. Each bound action is a typed sync function, so an entrypoint imports
only the composition root.

`python -m tau_dev.composition` writes the file for tau; a test fails when it is stale.
"""

import ast
import builtins
import json
import sys
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from tau_dev.layout import camel

Function = ast.FunctionDef | ast.AsyncFunctionDef
_ASYNC_CONTEXT_MANAGERS = {"AbstractAsyncContextManager", "AsyncContextManager"}


@dataclass(frozen=True)
class _Binding:
    statement: str  # the line that binds the name in actions.py
    target: str  # what the name refers to: `pathlib.Path`, or `datetime` for `import datetime`


@dataclass(frozen=True)
class _Action:
    module: str  # dotted, under app: `bus.message`, or `pr` for app/pr/__init__.py
    node: Function
    ports: dict[str, str]  # keyword-only parameter -> port
    bindings: dict[str, _Binding]  # every name the action's module binds at top level

    @property
    def name(self) -> str:
        return f"{self.module}.{self.node.name}"


def _head(node: ast.expr) -> str | None:
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
        case ast.Subscript(value=value) | ast.Call(func=value):
            return _head(value)
        case _:
            return None


def _entered(node: Function) -> bool:
    """Whether a provider is an async context manager, entered around the action, or called."""
    decorators = {_head(d) for d in node.decorator_list}
    match node:
        case ast.AsyncFunctionDef() if "asynccontextmanager" in decorators:
            return True
        case ast.FunctionDef(returns=returns) if "contextmanager" not in decorators:
            return returns is not None and _head(returns) in _ASYNC_CONTEXT_MANAGERS
        case _:
            raise ValueError(
                f"composition.{node.name} is neither a function nor an async context manager"
            )


def _module(root: str, path: str) -> str:
    """The module path of a file or folder under the package: `app` gives `tau.app`, and both
    `composition/__init__.py` and `composition` give `tau.composition`."""
    parts = PurePosixPath(path).with_suffix("").parts
    return ".".join((root, *(parts[:-1] if parts[-1] == "__init__" else parts)))


def _providers(package: Path, ports: Iterable[str], file: str) -> dict[str, bool]:
    """Each port's provider in the composition root, and whether it is entered."""
    tree = ast.parse((package / file).read_text(encoding="utf-8"))
    wanted = set(ports)
    return {
        node.name: _entered(node)
        for node in tree.body
        if isinstance(node, Function) and node.name in wanted
    }


def _modules(package: Path, actions: str) -> Iterator[tuple[str, ast.Module]]:
    for path in sorted((package / actions).rglob("*.py")):
        parts = path.relative_to(package / actions).with_suffix("").parts
        module = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        if module:
            yield module, ast.parse(path.read_text(encoding="utf-8"))


def _bindings(base: str, module: str, tree: ast.Module) -> dict[str, _Binding]:
    """Every name the module binds at top level, and how actions.py binds the same thing."""
    bindings: dict[str, _Binding] = {}
    for node in tree.body:
        match node:
            case ast.ImportFrom(module=str(source), names=names, level=0):
                for a in names:
                    alias = f" as {a.asname}" if a.asname not in (None, a.name) else ""
                    statement = f"from {source} import {a.name}{alias}"
                    bindings[a.asname or a.name] = _Binding(statement, f"{source}.{a.name}")
            case ast.Import(names=names):
                for a in names:
                    local = a.asname or a.name.split(".")[0]
                    alias = f" as {a.asname}" if a.asname else ""
                    bindings[local] = _Binding(
                        f"import {a.name}{alias}", a.name if a.asname else local
                    )
            case _:
                for name in _defined(node):
                    statement = f"from {base}.{module} import {name}"
                    bindings[name] = _Binding(statement, f"{base}.{module}.{name}")
    return bindings


def _defined(node: ast.stmt) -> list[str]:
    match node:
        case ast.ClassDef(name=name) | ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
            return [name]
        case ast.TypeAlias(name=ast.Name(id=name)) | ast.AnnAssign(target=ast.Name(id=name)):
            return [name]
        case ast.Assign(targets=targets):
            return [t.id for t in targets if isinstance(t, ast.Name)]
        case _:
            return []


def _expressions(node: ast.expr, *, annotation: bool) -> Iterator[ast.expr]:
    """Every expression in `node`. In an annotation, string forward references are read as code;
    a Literal's values and Annotated's metadata never are."""
    yield node
    match node:
        case ast.Constant(value=str(text)) if annotation:
            yield from _expressions(ast.parse(text, mode="eval").body, annotation=True)
        case ast.Subscript(value=value) if annotation and _head(value) == "Literal":
            yield from _expressions(value, annotation=True)
        case ast.Subscript(value=value, slice=ast.Tuple(elts=[first, *metadata])) if (
            annotation and _head(value) == "Annotated"
        ):
            yield from (
                *_expressions(value, annotation=True),
                *_expressions(first, annotation=True),
            )
            for item in metadata:
                yield from _expressions(item, annotation=False)
        case _:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.expr):
                    yield from _expressions(child, annotation=annotation)


def _target(node: ast.expr, bindings: dict[str, _Binding]) -> str | None:
    """The dotted name an expression refers to, through the module's imports."""
    match node:
        case ast.Name(id=name) if name in bindings:
            return bindings[name].target
        case ast.Attribute(value=value, attr=attr):
            base = _target(value, bindings)
            return f"{base}.{attr}" if base else None
        case _:
            return None


def _actions(package: Path, ports: Iterable[str], actions: str, port_path: str) -> list[_Action]:
    root = package.name
    protocols = {
        f"{_module(root, port_path.format(port=port))}.{camel(port)}": port for port in ports
    }
    found: list[_Action] = []
    base = _module(package.name, actions)
    for module, tree in _modules(package, actions):
        bindings = _bindings(base, module, tree)
        for node in tree.body:
            if isinstance(node, Function) and not node.name.startswith("_"):
                bound = {
                    arg.arg: port
                    for arg in node.args.kwonlyargs
                    if arg.annotation
                    for e in _expressions(arg.annotation, annotation=True)
                    if (port := protocols.get(_target(e, bindings) or ""))
                }
                found.append(_Action(module, node, bound, bindings))
    return sorted(found, key=lambda a: (a.module, a.node.name))


def _alias(module: str) -> str:
    return module.replace(".", "_")


def _parameter(arg: ast.arg, default: ast.expr | None, star: str = "") -> str:
    text = star + arg.arg + (f": {ast.unparse(arg.annotation)}" if arg.annotation else "")
    if default is None:
        return text
    return text + (" = " if arg.annotation else "=") + ast.unparse(default)


def _signature(action: _Action) -> tuple[list[str], list[str]]:
    """The bound action's parameters, and the arguments its call passes on."""
    args = action.node.args
    positional = [*args.posonlyargs, *args.args]
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults))
    params = [
        _parameter(a, d) for a, d in zip(positional, [*defaults, *args.defaults], strict=True)
    ]
    if args.posonlyargs:
        params.insert(len(args.posonlyargs), "/")
    passed = [a.arg for a in positional]
    if args.vararg:
        params.append(_parameter(args.vararg, None, "*"))
        passed.append(f"*{args.vararg.arg}")
    keywords = [
        (a, d)
        for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True)
        if a.arg not in action.ports
    ]
    if keywords and not args.vararg:
        params.append("*")
    params += [_parameter(a, d) for a, d in keywords]
    passed += [f"{a.arg}={a.arg}" for a, _ in keywords]
    if args.kwarg:
        params.append(_parameter(args.kwarg, None, "**"))
        passed.append(f"**{args.kwarg.arg}")
    return params, passed


def _body(action: _Action, providers: dict[str, bool]) -> list[str]:
    asynchronous = isinstance(action.node, ast.AsyncFunctionDef)
    for port in action.ports.values():
        if port not in providers:
            raise ValueError(
                f"{action.name} takes port {port}, which the composition root has no provider for"
            )
    entered = [(p, port) for p, port in action.ports.items() if providers[port]]
    if entered and not asynchronous:
        raise ValueError(f"{action.name} is sync but port {entered[0][1]} is async")
    _, passed = _signature(action)
    passed += [
        f"{p}={p}" if providers[port] else f"{p}=composition.{port}()"
        for p, port in action.ports.items()
    ]
    call = f"{_alias(action.module)}.{action.node.name}({', '.join(passed)})"
    if not asynchronous:
        return [f"    return {call}"]
    returns = ast.unparse(action.node.returns) if action.node.returns else "None"
    lines = [f"    async def go() -> {returns}:"]
    indent = "        "
    for p, port in entered:
        lines.append(f"{indent}async with composition.{port}() as {p}:")
        indent += "    "
    return [*lines, f"{indent}return await {call}", "", "    return asyncio.run(go())"]


def _arguments(action: _Action) -> list[ast.arg]:
    args = action.node.args
    every = [*args.posonlyargs, *args.args, args.vararg, *args.kwonlyargs, args.kwarg]
    return [a for a in every if a]


def _imported(action: _Action) -> Iterator[tuple[str, _Binding]]:
    """Each name the bound action's signature refers to, and how actions.py binds it."""
    args = action.node.args
    kept = [a for a in _arguments(action) if a.arg not in action.ports]
    defaults = dict(zip((a.arg for a in args.kwonlyargs), args.kw_defaults, strict=True))
    nodes = [
        *((a.annotation, True) for a in kept if a.annotation),
        *((d, False) for d in args.defaults),
        *((d, False) for a in kept if (d := defaults.get(a.arg))),
        *([(action.node.returns, True)] if action.node.returns else []),
    ]
    for node, annotation in nodes:
        for e in _expressions(node, annotation=annotation):
            if not isinstance(e, ast.Name):
                continue
            if e.id in action.bindings:
                yield e.id, action.bindings[e.id]
            elif not hasattr(builtins, e.id):
                raise ValueError(f"{action.name} refers to {e.id}, which its module does not bind")


def _bind(names: dict[str, str], name: str, target: str) -> None:
    if names.setdefault(name, target) != target:
        raise ValueError(f"{name} is bound to both {names[name]} and {target} in actions.py")


def render(package: Path, *, ports: Iterable[str], paths: Mapping[str, str]) -> str:
    """The text of the bound actions module for one package directory, its folders read from the
    architecture model's `paths`."""
    root = package.name
    folder = paths["actions"]
    app = _module(root, folder)
    providers = _providers(package, ports, paths["providers"])
    composition = _module(root, paths["providers"])
    actions = _actions(package, ports, folder, paths["port"])
    uses_async = any(isinstance(a.node, ast.AsyncFunctionDef) for a in actions)
    names: dict[str, str] = {"asyncio": "asyncio"} if uses_async else {}
    statements = {f"import {app}.{a.module} as {_alias(a.module)}" for a in actions}
    if any(a.ports for a in actions):
        _bind(names, "composition", composition)
        head, _, tail = composition.rpartition(".")
        alias = "" if tail == "composition" else " as composition"
        statements.add(f"from {head} import {tail}{alias}")
    for action in actions:
        _bind(names, _alias(action.module), f"{app}.{action.module}")
        _bind(names, f"{_alias(action.module)}_{action.node.name}", f"{app}.{action.name}")
        used = {_alias(action.module), "composition", "asyncio", "go"}
        for arg in _arguments(action):
            local = arg.arg not in action.ports or providers.get(action.ports[arg.arg])
            if local and arg.arg in used:
                raise ValueError(f"{action.name}'s parameter {arg.arg} would shadow {arg.arg}")
        for name, binding in _imported(action):
            _bind(names, name, binding.target)
            statements.add(binding.statement)
    blocks = [
        f"def {_alias(a.module)}_{a.node.name}({', '.join(_signature(a)[0])})"
        + (f" -> {ast.unparse(a.node.returns)}" if a.node.returns else "")
        + ":\n"
        + "\n".join(_body(a, providers))
        for a in actions
    ]
    head = [
        f"# Generated by `mise run composition:render` from {root}/{folder} (TEP-0004). "
        "Do not edit.",
        f'"""Every action in {root}/{folder}, bound to the composition root\'s providers."""',
        "",
        "from __future__ import annotations",
        "",
        *(["import asyncio", ""] if uses_async else []),
        *sorted(s for s in statements if s.startswith("import ")),
        *sorted(s for s in statements if s.startswith("from ")),
    ]
    return "\n".join(head) + "\n\n\n" + "\n\n\n".join(blocks) + "\n"


def main() -> None:
    """Write tau's `composition/actions.py` from the exported architecture registry."""
    package = (Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tau")).resolve()
    registry = json.loads((package.parents[1] / "schemas/generated/architecture.json").read_text())
    paths = registry["paths"]
    text = render(package, ports=tuple(registry["ports"]), paths=paths)
    (package / paths["bound"]).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
