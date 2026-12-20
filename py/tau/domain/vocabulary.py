"""TEP-3's derivation (C4): one resource noun derives every name, and every name parses back."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast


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


@dataclass(frozen=True, slots=True)
class ConceptRename:
    concept_id: str
    kind: str
    old_label: str
    new_label: str
    history_note: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "concept_id": self.concept_id,
            "kind": self.kind,
            "old_label": self.old_label,
            "new_label": self.new_label,
            "history_note": list(self.history_note),
        }


@dataclass(frozen=True, slots=True)
class RetiredLabelChange:
    concept_id: str
    kind: str
    label: str
    pref_label: str

    def to_dict(self) -> dict[str, str]:
        return {
            "concept_id": self.concept_id,
            "kind": self.kind,
            "label": self.label,
            "pref_label": self.pref_label,
        }


@dataclass(frozen=True, slots=True)
class ConceptChange:
    concept_id: str
    kind: str
    pref_label: str

    def to_dict(self) -> dict[str, str]:
        return {
            "concept_id": self.concept_id,
            "kind": self.kind,
            "pref_label": self.pref_label,
        }


@dataclass(frozen=True, slots=True)
class RenameManifest:
    renames: tuple[ConceptRename, ...]
    newly_retired_labels: tuple[RetiredLabelChange, ...]
    added_concepts: tuple[ConceptChange, ...]
    removed_concepts: tuple[ConceptChange, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "renames": [r.to_dict() for r in self.renames],
            "newly_retired_labels": [r.to_dict() for r in self.newly_retired_labels],
            "added_concepts": [c.to_dict() for c in self.added_concepts],
            "removed_concepts": [c.to_dict() for c in self.removed_concepts],
        }


def _concept_map(vocab: Mapping[str, Any], section: str) -> Mapping[str, Mapping[str, Any]]:
    raw = vocab.get(section, {})
    return cast(Mapping[str, Mapping[str, Any]], raw) if isinstance(raw, Mapping) else {}


def _str_tuple(raw: Any) -> tuple[str, ...]:
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        items = cast(Sequence[object], raw)
        return tuple(str(x) for x in items)
    return ()


def _diff_existing(
    cid: str,
    kind: str,
    old_entry: Mapping[str, Any],
    new_entry: Mapping[str, Any],
    renames: list[ConceptRename],
    newly_retired: list[RetiredLabelChange],
) -> None:
    old_label = str(old_entry["pref_label"])
    new_label = str(new_entry["pref_label"])
    if old_label != new_label:
        renames.append(
            ConceptRename(
                concept_id=cid,
                kind=kind,
                old_label=old_label,
                new_label=new_label,
                history_note=_str_tuple(new_entry.get("history_note")),
            )
        )
    old_hidden = set(_str_tuple(old_entry.get("hidden_labels")))
    new_hidden = set(_str_tuple(new_entry.get("hidden_labels")))
    for lbl in sorted(new_hidden - old_hidden):
        newly_retired.append(RetiredLabelChange(cid, kind, lbl, new_label))


def _diff_section(
    old_concepts: Mapping[str, Mapping[str, Any]],
    new_concepts: Mapping[str, Mapping[str, Any]],
    kind: str,
) -> RenameManifest:
    renames: list[ConceptRename] = []
    newly_retired: list[RetiredLabelChange] = []
    added: list[ConceptChange] = []
    removed: list[ConceptChange] = []

    for cid in sorted(set(old_concepts) | set(new_concepts)):
        if cid not in old_concepts:
            new_entry = new_concepts[cid]
            pref = str(new_entry["pref_label"])
            added.append(ConceptChange(cid, kind, pref))
            newly_retired.extend(
                RetiredLabelChange(cid, kind, lbl, pref)
                for lbl in sorted(set(_str_tuple(new_entry.get("hidden_labels"))))
            )
        elif cid not in new_concepts:
            removed.append(ConceptChange(cid, kind, str(old_concepts[cid]["pref_label"])))
        else:
            _diff_existing(cid, kind, old_concepts[cid], new_concepts[cid], renames, newly_retired)

    return RenameManifest(
        renames=tuple(renames),
        newly_retired_labels=tuple(newly_retired),
        added_concepts=tuple(added),
        removed_concepts=tuple(removed),
    )


def derive_rename_manifest(
    old_vocab: Mapping[str, Any], new_vocab: Mapping[str, Any]
) -> RenameManifest:
    """Compare two SKOS registries by concept ID and derive an LSC rename manifest."""
    parts = [
        _diff_section(_concept_map(old_vocab, section), _concept_map(new_vocab, section), kind)
        for section, kind in (("primitives", "primitive"), ("terms", "term"))
    ]
    return RenameManifest(
        renames=tuple(r for p in parts for r in p.renames),
        newly_retired_labels=tuple(r for p in parts for r in p.newly_retired_labels),
        added_concepts=tuple(c for p in parts for c in p.added_concepts),
        removed_concepts=tuple(c for p in parts for c in p.removed_concepts),
    )
