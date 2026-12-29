"""GLOSSARY.md as a view of the vocabulary registry (TEP-3), and the lint for retired words."""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from tau.domain.vocabulary import Resource, collection

HEADER = (
    "<!-- Rendered from schemas/vocabulary.cue by `tau docs glossary render`. "
    "Edit the registry, not this file. -->"
)
PREAMBLE = (
    "Canonical vocabulary for tau and its overlays. Use one exact term per concept across code, "
    "ADRs, specs, and PRs. A term is a primitive, a qualifier plus a primitive, or a domain noun "
    "(TEP-3). Sections run in the order a reader needs them: the primitives, how code is "
    "shaped, how it is called, what it runs on, the bus, how it ships, and how work is checked."
)
VERBS_INTRO = (
    "Use the standard verbs first. A registered verb is allowed only when it names a real-world "
    "transition CRUD would hide; register it in `schemas/vocabulary.cue` with its semantics "
    "before using it."
)
RETIRED_INTRO = (
    "A retired word fails the glossary lint anywhere outside a Markdown blockquote. A pattern "
    "is a regular expression for a word with a second, retired sense."
)


@dataclass(frozen=True, slots=True)
class Forbidden:
    pattern: str
    use: str


@dataclass(frozen=True, slots=True)
class Entry:
    name: str
    definition: str
    source: tuple[str, ...]
    hidden_labels: tuple[str, ...] = ()
    never: tuple[Forbidden, ...] = ()
    concept_id: str = ""
    alt_labels: tuple[str, ...] = ()
    history_note: tuple[str, ...] = ()
    exact_match: tuple[str, ...] = ()
    close_match: tuple[str, ...] = ()
    bounded_context: str = "control_plane"


@dataclass(frozen=True, slots=True)
class Group:
    name: str
    intro: str | None
    terms: tuple[Entry, ...]


@dataclass(frozen=True, slots=True)
class Glossary:
    primitives: tuple[Entry, ...]
    groups: tuple[Group, ...]
    resources: tuple[Resource, ...]
    verbs: tuple[tuple[str, str, str], ...]
    events: tuple[tuple[str, str], ...]
    initialisms: tuple[tuple[str, str], ...]


def forbidden(glossary: Glossary) -> tuple[Forbidden, ...]:
    """Each retired word: a `hidden_labels` entry or a `never` regex pattern."""
    entries = (*glossary.primitives, *(term for group in glossary.groups for term in group.terms))
    return tuple(
        rule
        for entry in entries
        for rule in (
            *(Forbidden(rf"\b{re.escape(word)}\b", entry.name) for word in entry.hidden_labels),
            *entry.never,
        )
    )


def lint(path: str, text: str, rules: Sequence[Forbidden]) -> tuple[str, ...]:
    """`path:line` for each retired word outside a blockquote (a record of what was said)."""
    compiled = [(re.compile(rule.pattern, re.IGNORECASE), rule.use) for rule in rules]
    return tuple(
        f"{path}:{number}: {match.group(0)!r} is retired; use {use}"
        for number, line in enumerate(text.splitlines(), 1)
        if not line.lstrip().startswith(">")
        for pattern, use in compiled
        if (match := pattern.search(line))
    )


PROSE_ROOT_FILES: tuple[str, ...] = ("README.md", "AGENTS.md")
PROSE_DIRS: tuple[str, ...] = ("harness", "docs", "plan")


@dataclass(frozen=True, slots=True)
class GlossaryLintResult:
    ok: bool
    files_checked: int
    hits: tuple[str, ...]
    errors: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "files_checked": self.files_checked,
            "hits": list(self.hits),
            "errors": list(self.errors),
        }


def is_excluded(rel_path: str, excludes: Sequence[str]) -> bool:
    """Return True when `rel_path` matches any exclude path prefix or glob pattern."""
    normalized = rel_path.lstrip("./")
    posix = PurePosixPath(normalized)
    for raw in excludes:
        pattern = raw.strip().lstrip("./").rstrip("/")
        if not pattern:
            continue
        if (
            normalized == pattern
            or normalized.startswith(f"{pattern}/")
            or fnmatch.fnmatch(normalized, pattern)
            or posix.match(pattern)
        ):
            return True
    return False


def lint_prose(
    files: Mapping[str, str],
    rules: Sequence[Forbidden],
    *,
    excludes: Sequence[str] = (),
) -> GlossaryLintResult:
    """Lint prose files against retired glossary rules, skipping excluded paths."""
    checked = 0
    hits: list[str] = []
    for rel_path in sorted(files):
        if is_excluded(rel_path, excludes):
            continue
        checked += 1
        hits.extend(lint(rel_path, files[rel_path], rules))
    return GlossaryLintResult(
        ok=not hits,
        files_checked=checked,
        hits=tuple(hits),
        errors=(),
    )


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def _code(text: str) -> str:
    """A code span, fenced with double backticks when `text` holds one (CommonMark 6.1)."""
    return f"`` {text} ``" if "`" in text else f"`{text}`"


def _name(name: str) -> str:
    return f"**`{name}`**" if name.endswith("/") else f"**{name}**"


def _table(head: tuple[str, ...], rows: list[tuple[str, ...]]) -> list[str]:
    return [
        "| " + " | ".join(head) + " |",
        "| " + " | ".join(":---" for _ in head) + " |",
        *("| " + " | ".join(_cell(c) for c in row) + " |" for row in rows),
        "",
    ]


def _section(title: str, intro: str | None, table: list[str]) -> list[str]:
    return [f"## {title}", "", *([intro, ""] if intro else []), *table]


def render_glossary(glossary: Glossary) -> str:
    entries = [*glossary.primitives, *(t for g in glossary.groups for t in g.terms)]
    lines = [HEADER, "", "# Glossary", "", PREAMBLE, ""]
    lines += _section(
        "Primitives",
        None,
        _table(
            ("Primitive", "Meaning", "Source"),
            [(_name(p.name), p.definition, "; ".join(p.source)) for p in glossary.primitives],
        ),
    )
    for group in glossary.groups:
        rows = [(_name(t.name), t.definition) for t in group.terms]
        lines += _section(group.name, group.intro, _table(("Term", "Meaning"), rows))
    lines += _section(
        "Resources",
        None,
        _table(
            ("Resource", "Namespace", "Collection"),
            [
                (f"`{r.name}`", f"`{r.parent}`" if r.parent else "—", f"`{collection(r)}`")
                for r in glossary.resources
            ],
        ),
    )
    lines += _section(
        "Verbs",
        VERBS_INTRO,
        _table(
            ("Verb", "Kind", "Semantics"), [(f"`{v}`", k.title(), s) for v, k, s in glossary.verbs]
        ),
    )
    lines += _section(
        "Event words",
        None,
        _table(("Event word", "Semantics"), [(f"`{e}`", s) for e, s in glossary.events]),
    )
    lines += _section(
        "Initialisms",
        None,
        _table(("Initialism", "Expands to"), [(i, x) for i, x in glossary.initialisms]),
    )
    retired = [(w, e.name) for e in entries for w in e.hidden_labels]
    retired += [(_code(f.pattern), f.use) for e in entries for f in e.never]
    lines += _section("Retired words", RETIRED_INTRO, _table(("Word or pattern", "Use"), retired))
    return "\n".join(lines).rstrip("\n") + "\n"
