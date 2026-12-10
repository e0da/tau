"""Default loader for the vocabulary registry: `cue export` of schemas/vocabulary.cue."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import NotRequired, TypedDict, cast

from tau.domain.glossary import Entry, Forbidden, Glossary, Group
from tau.domain.vocabulary import Resource, Vocabulary, vocabulary_from


class _Forbidden(TypedDict):
    pattern: str
    use: str


class _Entry(TypedDict):
    definition: str
    source: list[str]
    replaces: NotRequired[list[str]]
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


def _export(registry: Path) -> _Registry:
    exported = subprocess.run(
        ["cue", "export", str(registry), "-e", "vocabulary", "--out", "json"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return cast(_Registry, json.loads(exported))


def load_vocabulary(registry: Path) -> Vocabulary:
    return vocabulary_from(cast(dict[str, dict[str, dict[str, str]]], _export(registry)))


def _entry(name: str, raw: _Entry) -> Entry:
    return Entry(
        name=name,
        definition=raw["definition"],
        source=tuple(raw["source"]),
        replaces=tuple(raw.get("replaces", [])),
        never=tuple(Forbidden(f["pattern"], f["use"]) for f in raw.get("never", [])),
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
