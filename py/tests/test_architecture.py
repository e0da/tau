"""Structural architecture tests enforcing hexagonal boundaries (ADR-0003)."""

from __future__ import annotations

import ast
import contextlib
import functools
import importlib
import inspect
import io
import pkgutil
import re
import subprocess
from pathlib import Path

import tau
import tau.app
from tau.adapters.vocabulary import load_vocabulary
from tau.domain.vocabulary import derive, parse_cli, parse_event_type, parse_module
from tau.entrypoints.cli import build_parser

REPO_ROOT = Path(__file__).resolve().parents[2]
REGISTRY = REPO_ROOT / "schemas" / "vocabulary.cue"


def test_protocols_live_only_in_tau_contracts() -> None:
    """Every typing.Protocol subclass (checked at runtime) must live under tau.contracts."""
    violations: list[str] = []
    for modinfo in pkgutil.walk_packages(tau.__path__, prefix=f"{tau.__name__}."):
        if modinfo.name.startswith("tau.contracts.") or modinfo.name == "tau.contracts":
            continue
        mod = importlib.import_module(modinfo.name)
        for name, obj in inspect.getmembers(mod, inspect.isclass):
            if obj.__module__ == modinfo.name and getattr(obj, "_is_protocol", False):
                violations.append(f"{modinfo.name}.{name}")
    assert not violations, "Protocols defined outside tau.contracts:\n" + "\n".join(violations)


def _registered_verbs() -> frozenset[str]:
    """The verbs registered in schemas/vocabulary.cue."""
    return load_vocabulary(REGISTRY).verbs


def test_verb_registry_holds_the_standard_and_registered_verbs() -> None:
    """The loader reads the registry, so an empty or misread registry cannot pass the verb test."""
    assert {
        "get",
        "list",
        "create",
        "update",
        "delete",
        "ready",
        "merge",
        "drain",
    } <= _registered_verbs()


def _public_app_functions() -> tuple[tuple[str, str], ...]:
    """(module, name) for every public function defined in tau.app or a module beneath it."""
    modules = (
        tau.app.__name__,
        *(m.name for m in pkgutil.walk_packages(tau.app.__path__, prefix=f"{tau.app.__name__}.")),
    )
    return tuple(
        (module, name)
        for module in modules
        for name, obj in inspect.getmembers(importlib.import_module(module), inspect.isfunction)
        if obj.__module__ == module and not name.startswith("_")
    )


def test_app_walk_finds_the_actions() -> None:
    """The walk reaches nested namespaces, so the verb test cannot pass on an empty walk."""
    found = set(_public_app_functions())
    assert {("tau.app.pr", "merge"), ("tau.app.chatgpt.conversation", "export")} <= found


def test_public_app_functions_are_registered_verbs() -> None:
    """Every public function defined in tau.app is named by a verb in the vocabulary registry."""
    verbs = _registered_verbs()
    violations = {
        f"{module}.{name}" for module, name in _public_app_functions() if name not in verbs
    }
    assert violations == set(), "Public app/ functions whose names are not registered verbs:\n" + (
        "\n".join(f"  {v}" for v in sorted(violations))
    )


REPO_FOLDERS = frozenset(
    {".config", ".github", ".vscode", "config", "docs", "hosts", "models", "schemas"}
)


def _tracked(*args: str) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=True, check=True
    ).stdout
    return out.splitlines()


def _workspaces() -> frozenset[str]:
    """The workspaces AGENTS.md names in its "runtime-native workspaces (...)" bullet."""
    text = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    listed = re.search(r"runtime-native workspaces \(([^)]*)\)", text)
    assert listed, "AGENTS.md no longer names its workspaces"
    return frozenset(re.findall(r"`([\w.-]+)/`", listed.group(1)))


def test_no_tracked_file_is_executable() -> None:
    """Programs are entrypoints in [project.scripts], never loose executables."""
    executables = [
        line.split("\t", 1)[1] for line in _tracked("ls-files", "-s") if line.startswith("100755")
    ]
    assert executables == []


def test_top_level_directories_are_workspaces_or_repo_folders() -> None:
    directories = {path.split("/", 1)[0] for path in _tracked("ls-files") if "/" in path}
    assert directories - _workspaces() - REPO_FOLDERS == set()


def _str_constants(tree: ast.Module) -> dict[str, str]:
    """Module-level `NAME = "text"` assignments."""
    return {
        target.id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
        for target in node.targets
        if isinstance(target, ast.Name)
    }


def _resolve(given: list[ast.expr], constants: dict[str, str]) -> str:
    """The text a prefix argument names, or `?` when it is not a string constant."""
    match given:
        case [ast.Constant(value=str(text))]:
            return text
        case [ast.Name(id=name)]:
            return constants.get(name, "?")
        case _:
            return "?"


def _type_id_names(tree: ast.Module) -> frozenset[str]:
    """The names a module binds to the TypeID class: `from typeid import TypeID [as X]`."""
    return frozenset(
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "typeid"
        for alias in node.names
        if alias.name == "TypeID"
    )


def _minted_prefix(call: ast.Call, names: frozenset[str], constants: dict[str, str]) -> str | None:
    """The prefix a call mints a TypeID with (`?` if not a constant), or None if it mints none."""
    func = call.func
    keyword = [kw.value for kw in call.keywords if kw.arg == "prefix"]
    if (isinstance(func, ast.Name) and func.id in names) or (
        isinstance(func, ast.Attribute) and func.attr == "TypeID"
    ):
        return _resolve(keyword or call.args[:1], constants)
    if (
        isinstance(func, ast.Attribute)
        and func.attr == "from_uuid"
        and isinstance(func.value, ast.Name)
        and func.value.id in names
    ):
        return _resolve(keyword or call.args[1:2], constants)
    return None


def _type_id_calls_in(source: str, tree: ast.Module) -> list[tuple[str, str]]:
    """(`source:line:column`, prefix) for every call in one module that mints a TypeID."""
    constants, names = _str_constants(tree), _type_id_names(tree)
    return [
        (f"{source}:{node.lineno}:{node.col_offset}", prefix)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and (prefix := _minted_prefix(node, names, constants)) is not None
    ]


def _tau_modules() -> list[tuple[str, ast.Module]]:
    return [
        (str(path.relative_to(REPO_ROOT)), ast.parse(path.read_text(encoding="utf-8")))
        for path in sorted((REPO_ROOT / "py" / "tau").rglob("*.py"))
    ]


def _type_id_calls() -> list[tuple[str, str]]:
    return [call for source, tree in _tau_modules() for call in _type_id_calls_in(source, tree)]


MINTING = """
from typeid import TypeID as Tid
P = "member"
a, b = Tid(prefix=P), Tid(prefix="x")
c = Tid.from_uuid(u, prefix="y")
d = Tid.from_uuid(u, "z")
e = Tid.from_string("q_01")
"""


def test_type_id_walk_follows_aliases_from_uuid_and_calls_sharing_a_line() -> None:
    calls = _type_id_calls_in("m.py", ast.parse(MINTING))
    assert sorted(prefix for _, prefix in calls) == ["member", "x", "y", "z"]
    assert len({site for site, _ in calls}) == len(calls)


def test_type_id_walk_finds_the_minted_prefixes() -> None:
    """The walk resolves constants, so the prefix test cannot pass on an empty walk."""
    assert {"member", "message"} <= {prefix for _, prefix in _type_id_calls()}


def test_every_type_id_prefix_is_a_registered_constant() -> None:
    """TEP-3's TypeID prefix check: each `TypeID(...)` names a prefix in `id_prefixes`."""
    registered = load_vocabulary(REGISTRY).type_id_prefixes
    violations = [(site, p) for site, p in _type_id_calls() if p not in registered]
    assert violations == [], "TypeID calls naming an unregistered or non-constant prefix"


APP = REPO_ROOT / "py" / "tau" / "app"


def test_every_app_module_is_derived_from_a_registered_resource() -> None:
    """TEP-3's derivation check: each app/ module sits where C4 derives its resource's."""
    vocabulary = load_vocabulary(REGISTRY)
    violations: list[str] = []
    for path in sorted(APP.rglob("*.py")):
        module = f"app/{path.relative_to(APP).as_posix()}"
        if module == "app/__init__.py":
            continue
        try:
            parse_module(vocabulary, module)
        except ValueError as err:
            violations.append(str(err))
    assert violations == []


def _help(parser: object, path: tuple[str, ...]) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
        parser.parse_args([*path, "--help"])  # type: ignore[attr-defined]
    return out.getvalue()


@functools.cache
def _cli_commands() -> tuple[str, ...]:
    """Every leaf command, found through each parser's help: its subcommands are `{a,b}`."""
    parser = build_parser()

    def walk(path: tuple[str, ...]) -> list[str]:
        _, _, positionals = _help(parser, path).partition("positional arguments:")
        choices = re.search(r"^\s+\{([\w,-]+)\}", positionals, re.MULTILINE)
        if choices is None:
            return [" ".join(("tau", *path))]
        return [leaf for c in choices.group(1).split(",") for leaf in walk((*path, c))]

    return tuple(walk(()))


def test_cli_walk_finds_nested_commands() -> None:
    """The walk descends every level, so the CLI test cannot pass on an empty walk."""
    assert {"tau docs check", "tau repo git-hook run", "tau bus inbox watch"} <= set(
        _cli_commands()
    )


def test_every_cli_command_is_derived_from_an_action() -> None:
    """TEP-3's derivation check: each command parses by C4 and names an app/ action."""
    vocabulary = load_vocabulary(REGISTRY)
    violations: list[str] = []
    for command in _cli_commands():
        try:
            derived = derive(vocabulary, *parse_cli(vocabulary, command))
        except ValueError as err:
            violations.append(f"{command}: {err}")
            continue
        module, _, verb = f"tau.app.{derived.action}".rpartition(".")
        if not callable(getattr(importlib.import_module(module), verb, None)):
            violations.append(f"{command}: no action {derived.action}")
    assert violations == []


def _string_literals_in(source: str, tree: ast.Module) -> list[tuple[str, str]]:
    """(`source:line:column`, text) for every string constant in one module."""
    return [
        (f"{source}:{node.lineno}:{node.col_offset}", node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]


def test_string_walk_keeps_literals_sharing_a_line() -> None:
    tree = ast.parse('EVENT = {"type": "tau.bus.message.published", "source": "/member/x"}')
    found = _string_literals_in("m.py", tree)
    assert {text for _, text in found} == {
        "type",
        "tau.bus.message.published",
        "source",
        "/member/x",
    }
    assert len({site for site, _ in found}) == len(found)


def test_every_cloudevent_type_literal_is_derived() -> None:
    """TEP-3's derivation check: a `tau.<...>.<event>` literal parses as a CloudEvent type."""
    vocabulary = load_vocabulary(REGISTRY)
    shaped = {
        site: text
        for source, tree in _tau_modules()
        for site, text in _string_literals_in(source, tree)
        if re.fullmatch(r"tau(\.[a-z_]+)+", text) and text.rpartition(".")[2] in vocabulary.events
    }
    violations: list[str] = []
    for site, text in shaped.items():
        try:
            parse_event_type(vocabulary, text)
        except ValueError as err:
            violations.append(f"{site}: {err}")
    assert violations == []
