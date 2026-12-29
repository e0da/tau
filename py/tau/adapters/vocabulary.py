"""Default loader for the vocabulary registry: `cue export` of schemas/vocabulary.cue."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, NotRequired, TypedDict, cast

from tau.domain.glossary import Entry, Forbidden, Glossary, Group
from tau.domain.vocabulary import Resource, Vocabulary, vocabulary_from


class _Forbidden(TypedDict):
    pattern: str
    use: str


class _Entry(TypedDict):
    pref_label: str
    definition: str
    source: list[str]
    alt_labels: NotRequired[list[str]]
    hidden_labels: NotRequired[list[str]]
    history_note: NotRequired[list[str]]
    exact_match: NotRequired[list[str]]
    close_match: NotRequired[list[str]]
    bounded_context: NotRequired[str]
    never: NotRequired[list[_Forbidden]]
    group: NotRequired[str]


class _Resource(TypedDict):
    parent: NotRequired[str]
    plural: NotRequired[str]


class _Verb(TypedDict):
    kind: str
    semantics: str


class _Registry(TypedDict):
    primitives: dict[str, _Entry]
    groups: dict[str, dict[str, str]]
    terms: dict[str, _Entry]
    verbs: dict[str, _Verb]
    resources: dict[str, _Resource]
    events: dict[str, dict[str, str]]
    initialisms: dict[str, dict[str, str]]


def vet_vocabulary(registry: Path) -> str | None:
    """Validate `registry` with `cue vet -c`, returning an error message on failure."""
    if not registry.is_file():
        return f"vocabulary registry not found: {registry}"
    cue = shutil.which("cue")
    if cue is None:
        return "cue binary not found on PATH"
    vet = subprocess.run(
        [cue, "vet", "-c", str(registry)],
        capture_output=True,
        text=True,
        check=False,
    )
    if vet.returncode != 0:
        detail = vet.stderr.strip() or vet.stdout.strip() or f"exit {vet.returncode}"
        return f"cue vet failed for {registry}:\n{detail}"
    return None


def _export(registry: Path) -> _Registry:
    exported = subprocess.run(
        ["cue", "export", str(registry), "-e", "vocabulary", "--out", "json"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return cast(_Registry, json.loads(exported))


def load_vocabulary_json(path: Path) -> dict[str, Any]:
    if path.suffix == ".cue":
        return cast(dict[str, Any], _export(path))
    return cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))


def load_vocabulary(registry: Path) -> Vocabulary:
    return vocabulary_from(cast(dict[str, dict[str, dict[str, str]]], _export(registry)))


def _entry(concept_id: str, raw: _Entry) -> Entry:
    return Entry(
        name=raw["pref_label"],
        definition=raw["definition"],
        source=tuple(raw["source"]),
        hidden_labels=tuple(raw.get("hidden_labels", [])),
        never=tuple(Forbidden(f["pattern"], f["use"]) for f in raw.get("never", [])),
        concept_id=concept_id,
        alt_labels=tuple(raw.get("alt_labels", [])),
        history_note=tuple(raw.get("history_note", [])),
        exact_match=tuple(raw.get("exact_match", [])),
        close_match=tuple(raw.get("close_match", [])),
        bounded_context=raw.get("bounded_context", "control_plane"),
    )


def load_glossary(registry: Path) -> Glossary:
    data = _export(registry)
    return Glossary(
        primitives=tuple(_entry(n, e) for n, e in data["primitives"].items()),
        groups=tuple(
            Group(
                name=g,
                intro=meta.get("intro"),
                terms=tuple(_entry(n, e) for n, e in data["terms"].items() if e.get("group") == g),
            )
            for g, meta in data["groups"].items()
        ),
        resources=tuple(
            Resource(name=n, parent=r.get("parent"), plural=r.get("plural"))
            for n, r in data["resources"].items()
        ),
        verbs=tuple((v, e["kind"], e["semantics"]) for v, e in data["verbs"].items()),
        events=tuple((e, m["semantics"]) for e, m in data["events"].items()),
        initialisms=tuple((i, m["expands"]) for i, m in data["initialisms"].items()),
    )
