"""TEP-3's derivation (C4): one resource noun derives every name, and every name parses back."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Resource:
    name: str
    parent: str | None = None
    plural: str | None = None


@dataclass(frozen=True, slots=True)
class Vocabulary:
    resources: Mapping[str, Resource]
    verbs: frozenset[str]
    events: frozenset[str]
    type_id_prefixes: frozenset[str]


@dataclass(frozen=True, slots=True)
class Derived:
    module: str
    action: str
    cli: str
    type_id_prefix: str
    cue_definition: str
    topic: str
    collection: str
    not_found: str


def _resource(vocabulary: Vocabulary, name: str) -> Resource:
    if name not in vocabulary.resources:
        raise ValueError(f"no such resource: {name}")
    return vocabulary.resources[name]


def _path(vocabulary: Vocabulary, resource: Resource) -> list[str]:
    if not resource.parent:
        return [resource.name]
    prefix = f"{resource.parent}_"
    if resource.name.startswith(prefix):
        leaf = resource.name.removeprefix(prefix)
        if leaf and (
            leaf not in vocabulary.resources or vocabulary.resources[leaf].parent != resource.parent
        ):
            return [resource.parent, leaf]
    return [resource.parent, resource.name]


def _module(vocabulary: Vocabulary, resource: Resource) -> str:
    return (
        f"app/{'/'.join(_path(vocabulary, resource))}.py"
        if resource.parent
        else f"app/{resource.name}/__init__.py"
    )


def collection(resource: Resource) -> str:
    """C4's collection: the registered plural, or `<noun>s`."""
    return resource.plural or f"{resource.name}s"


def derive(vocabulary: Vocabulary, resource: str, verb: str) -> Derived:
    """Every name C4 derives for `verb` on `resource`."""
    entry = _resource(vocabulary, resource)
    if verb not in vocabulary.verbs:
        raise ValueError(f"no such verb: {verb}")
    path = _path(vocabulary, entry)
    return Derived(
        module=_module(vocabulary, entry),
        action=".".join([*path, verb]),
        cli=" ".join(["tau", *(p.replace("_", "-") for p in path), verb]),
        type_id_prefix=entry.name,
        cue_definition="#" + "".join(w.title() for w in entry.name.split("_")),
        topic=entry.name,
        collection=collection(entry),
        not_found=f"no such {entry.name.replace('_', ' ')}",
    )


def event_type(vocabulary: Vocabulary, resource: str, event: str) -> str:
    """The CloudEvent type `tau.[<ns>.]<x>.<e>`."""
    if event not in vocabulary.events:
        raise ValueError(f"no such event word: {event}")
    return ".".join(["tau", *_path(vocabulary, _resource(vocabulary, resource)), event])


def _parse_path(vocabulary: Vocabulary, path: list[str]) -> str:
    """The resource whose derived path is exactly `path`, which parses from the right."""
    if not path:
        raise ValueError("no such resource: (none)")
    if path[-1] in vocabulary.resources:
        entry = vocabulary.resources[path[-1]]
        if _path(vocabulary, entry) == path:
            return entry.name
    qualified = "_".join(path)
    if (
        len(path) > 1
        and qualified in vocabulary.resources
        and _path(vocabulary, vocabulary.resources[qualified]) == path
    ):
        return qualified
    raise ValueError(f"no such resource at {'.'.join(path)}")


def _verb(vocabulary: Vocabulary, verb: str) -> str:
    if verb not in vocabulary.verbs:
        raise ValueError(f"no such verb: {verb}")
    return verb


def _split(text: str, sep: str, what: str) -> list[str]:
    if sep not in text:
        raise ValueError(f"no such {what}: {text}")
    return text.split(sep)


def parse_action(vocabulary: Vocabulary, action: str) -> tuple[str, str]:
    *path, verb = _split(action, ".", "action")
    return _parse_path(vocabulary, path), _verb(vocabulary, verb)


def parse_cli(vocabulary: Vocabulary, cli: str) -> tuple[str, str]:
    program, *path, verb = _split(cli, " ", "command")
    if program != "tau" or any("_" in p for p in path):
        raise ValueError(f"no such command: {cli}")
    return _parse_path(vocabulary, [p.replace("-", "_") for p in path]), _verb(
        vocabulary, verb.replace("-", "_")
    )


def parse_event_type(vocabulary: Vocabulary, type_: str) -> tuple[str, str]:
    prefix, *path, event = _split(type_, ".", "event type")
    if prefix != "tau" or event not in vocabulary.events:
        raise ValueError(f"no such event type: {type_}")
    return _parse_path(vocabulary, path), event


def parse_module(vocabulary: Vocabulary, module: str) -> str:
    """The resource whose actions `module` holds: `app/<ns>/<x>.py` or `app/<x>/__init__.py`."""
    if not (module.startswith("app/") and module.endswith(".py")):
        raise ValueError(f"no such module: {module}")
    *path, last = module.removeprefix("app/").removesuffix(".py").split("/")
    resource = _parse_path(vocabulary, path if last == "__init__" else [*path, last])
    if _module(vocabulary, vocabulary.resources[resource]) != module:
        raise ValueError(f"no such module: {module}")
    return resource


def parse_type_id(vocabulary: Vocabulary, type_id: str) -> str:
    """The resource a TypeID names: its prefix is everything before the last `_`."""
    prefix = type_id.rpartition("_")[0]
    return _resource(vocabulary, prefix).name


def vocabulary_from(data: Mapping[str, Mapping[str, Mapping[str, str]]]) -> Vocabulary:
    """The derivation's view of the registry, from `cue export` of `vocabulary`."""
    return Vocabulary(
        resources={
            name: Resource(name=name, parent=entry.get("parent"), plural=entry.get("plural"))
            for name, entry in data["resources"].items()
        },
        verbs=frozenset(data["verbs"]),
        events=frozenset(data["events"]),
        type_id_prefixes=frozenset(data["id_prefixes"]),
    )
