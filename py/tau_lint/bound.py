"""Render `bootstrap/actions.py`: every action in app/, bound to the composition root (TEP-0004).

An action takes its ports as keyword-only parameters typed by their Protocols. Its bound form
drops them and asks bootstrap's provider for each port, the function named for it: a provider
returning an async context manager is entered around the action, any other is called. Each
bound action is a typed sync function, so an entrypoint imports only bootstrap.

`python -m tau_lint.bound` writes the file for tau; a test fails when it is stale.
"""

import ast
import builtins
import json
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from tau_lint.layout import camel, type_names

Function = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class _Action:
    module: str  # dotted, under app: `bus.message`, or `pr` for app/pr/__init__.py
    node: Function
    ports: dict[str, str]  # keyword-only parameter -> port


def _providers(package: Path, ports: Iterable[str]) -> dict[str, bool]:
    """Each port's provider in bootstrap, and whether it is an async context manager."""
    tree = ast.parse((package / "bootstrap" / "__init__.py").read_text(encoding="utf-8"))
    return {
        node.name: "AsyncContextManager" in ast.unparse(node.returns or ast.Constant(None))
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in set(ports)
    }


def _modules(package: Path) -> Iterator[tuple[str, ast.Module]]:
    for path in sorted((package / "app").rglob("*.py")):
        parts = path.relative_to(package / "app").with_suffix("").parts
        module = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        if module:
            yield module, ast.parse(path.read_text(encoding="utf-8"))


def _actions(package: Path, ports: Iterable[str]) -> list[tuple[_Action, ast.Module]]:
    classes = {camel(port): port for port in ports}
    found: list[tuple[_Action, ast.Module]] = []
    for module, tree in _modules(package):
        for node in tree.body:
            if isinstance(node, Function) and not node.name.startswith("_"):
                bound = {
                    arg.arg: next(classes[n] for n in type_names(arg.annotation) if n in classes)
                    for arg in node.args.kwonlyargs
                    if arg.annotation and any(n in classes for n in type_names(arg.annotation))
                }
                found.append((_Action(module, node, bound), tree))
    return found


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
    name = f"{action.module}.{action.node.name}"
    asynchronous = isinstance(action.node, ast.AsyncFunctionDef)
    entered = [(p, port) for p, port in action.ports.items() if providers[port]]
    if entered and not asynchronous:
        raise ValueError(f"{name} is sync but port {entered[0][1]} is async")
    _, passed = _signature(action)
    passed += [
        f"{p}={p}" if providers[port] else f"{p}=bootstrap.{port}()"
        for p, port in action.ports.items()
    ]
    call = f"{_alias(action.module)}.{action.node.name}({', '.join(passed)})"
    if not asynchronous:
        return [f"    return {call}"]
    returns = ast.unparse(action.node.returns) if action.node.returns else "None"
    lines = [f"    async def go() -> {returns}:"]
    indent = "        "
    for p, port in entered:
        lines.append(f"{indent}async with bootstrap.{port}() as {p}:")
        indent += "    "
    return [*lines, f"{indent}return await {call}", "", "    return asyncio.run(go())"]


def _bound_names(action: _Action) -> set[str]:
    """Every name the bound action's signature refers to, outside builtins."""
    args = action.node.args
    kept = [
        a
        for a in [*args.posonlyargs, *args.args, args.vararg, *args.kwonlyargs, args.kwarg]
        if a and a.arg not in action.ports
    ]
    kw_defaults = dict(zip((a.arg for a in args.kwonlyargs), args.kw_defaults, strict=True))
    nodes = [
        *(a.annotation for a in kept if a.annotation),
        *args.defaults,
        *(d for a in kept if (d := kw_defaults.get(a.arg))),
        *([action.node.returns] if action.node.returns else []),
    ]
    return {
        n.id
        for node in nodes
        for n in ast.walk(node)
        if isinstance(n, ast.Name) and not hasattr(builtins, n.id)
    }


def _sources(root: str, module: str, tree: ast.Module) -> dict[str, str]:
    """Where each name the module binds at top level comes from: `from <source> import <name>`."""
    sources: dict[str, str] = {}
    for node in tree.body:
        match node:
            case ast.ImportFrom(module=str(source), names=names, level=0):
                sources |= {(a.asname or a.name): f"{source}:{a.name}" for a in names}
            case (
                ast.ClassDef(name=name)
                | ast.FunctionDef(name=name)
                | ast.TypeAlias(name=ast.Name(id=name))
            ):
                sources[name] = f"{root}.app.{module}:{name}"
            case ast.Assign(targets=targets):
                for target in targets:
                    if isinstance(target, ast.Name):
                        sources[target.id] = f"{root}.app.{module}:{target.id}"
            case ast.AnnAssign(target=ast.Name(id=name)):
                sources[name] = f"{root}.app.{module}:{name}"
            case _:
                pass
    return sources


def render(package: Path, *, ports: Iterable[str]) -> str:
    """The text of `bootstrap/actions.py` for one package directory."""
    root = package.name
    providers = _providers(package, ports)
    actions = _actions(package, ports)
    imports: dict[str, str] = {}
    for action, tree in actions:
        sources = _sources(root, action.module, tree)
        for name in sorted(_bound_names(action)):
            source = sources[name]
            if imports.setdefault(name, source) != source:
                raise ValueError(f"{name} is imported from both {imports[name]} and {source}")
    blocks = [
        f"def {_alias(a.module)}_{a.node.name}({', '.join(_signature(a)[0])})"
        + (f" -> {ast.unparse(a.node.returns)}" if a.node.returns else "")
        + ":\n"
        + "\n".join(_body(a, providers))
        for a, _ in sorted(actions, key=lambda pair: (pair[0].module, pair[0].node.name))
    ]
    uses_async = any(isinstance(a.node, ast.AsyncFunctionDef) for a, _ in actions)
    plain = sorted({f"import {root}.app.{a.module} as {_alias(a.module)}" for a, _ in actions})
    froms = sorted(
        {f"from {s.split(':')[0]} import {s.split(':')[1]}" for s in imports.values()}
        | ({f"from {root} import bootstrap"} if any(a.ports for a, _ in actions) else set())
    )
    head = [
        f"# Generated by `mise run bootstrap:render` from {root}/app (TEP-0004). Do not edit.",
        f'"""Every action in {root}/app, bound to the composition root\'s providers."""',
        "",
        "from __future__ import annotations",
        "",
        *(["import asyncio", ""] if uses_async else []),
        *plain,
        *froms,
    ]
    return "\n".join(head) + "\n\n\n" + "\n\n\n".join(blocks) + "\n"


def main() -> None:
    """Write tau's `bootstrap/actions.py` from the exported architecture registry."""
    package = (Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tau")).resolve()
    registry = json.loads((package.parents[1] / "schemas/generated/architecture.json").read_text())
    text = render(package, ports=tuple(registry["ports"]))
    (package / "bootstrap" / "actions.py").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
