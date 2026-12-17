"""Pure domain logic for big-bang docs migration and the no-prose-docs check."""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

DocClass = Literal["core", "migrate", "pointer"]
IssueKind = Literal["documentation", "adr"]

INDEX_MARKER = "<!-- tau:docs-index -->"
_POINTER_RE = re.compile(r"^Moved to #([1-9][0-9]*)\.\n?$")
_MIGRATED_FROM_RE = re.compile(r"<!--\s*tau:migrated-from\s+(\S+)\s*-->")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_FRONTMATTER_TITLE_RE = re.compile(r"^title:\s*(.+)$", re.MULTILINE)
_FRONTMATTER_KIND_RE = re.compile(r"^kind:\s*(\S+)\s*$", re.MULTILINE)
_H1_RE = re.compile(r"^#\s+(.+)$", re.MULTILINE)

_SESSION_FILENAMES = frozenset({"AGENTS.md", "CLAUDE.md", "SKILL.md"})
_CONVENTION_FILENAMES = frozenset(
    {"LICENSE", "LICENSE.md", "SECURITY.md", "CONTRIBUTING.md", "CODE_OF_CONDUCT.md"}
)
_CORE_DIR_PREFIXES = (
    ".claude/rules/",
    ".cursor/rules/",
    ".windsurf/rules/",
    ".github/ISSUE_TEMPLATE/",
    ".github/PULL_REQUEST_TEMPLATE/",
    "schemas/",
)
_CORE_EXACT_PATHS = frozenset(
    {
        ".github/PULL_REQUEST_TEMPLATE.md",
        ".github/CODEOWNERS",
    }
)
_TEST_FIXTURE_SEGMENTS = frozenset({"tests", "fixtures", "testdata", "golden"})


@dataclass(frozen=True, slots=True)
class InventoryEntry:
    path: str
    classification: DocClass
    reason: str
    issue_kind: IssueKind | None = None
    referenced_by: tuple[str, ...] = ()
    pointer_issue: int | None = None


@dataclass(frozen=True, slots=True)
class MigrationInventory:
    entries: tuple[InventoryEntry, ...]

    @property
    def core(self) -> tuple[InventoryEntry, ...]:
        return tuple(e for e in self.entries if e.classification == "core")

    @property
    def to_migrate(self) -> tuple[InventoryEntry, ...]:
        return tuple(e for e in self.entries if e.classification == "migrate")

    @property
    def pointers(self) -> tuple[InventoryEntry, ...]:
        return tuple(e for e in self.entries if e.classification == "pointer")


@dataclass(frozen=True, slots=True)
class NoProseViolation:
    path: str
    reason: str


def is_valid_pointer(text: str) -> int | None:
    match = _POINTER_RE.match(text)
    return int(match.group(1)) if match else None


def format_pointer(issue_number: int) -> str:
    return f"Moved to #{issue_number}.\n"


def migrated_from_marker(path: str) -> str:
    return f"<!-- tau:migrated-from {path} -->"


def parse_migrated_from(body: str) -> str | None:
    match = _MIGRATED_FROM_RE.search(body)
    return match.group(1) if match else None


def is_candidate_doc(path: str) -> bool:
    return path.endswith(".md") and not path.startswith(".git/")


def is_core_path(path: str) -> str | None:
    p = PurePosixPath(path)
    name = p.name
    reason: str | None = None
    if name in _SESSION_FILENAMES:
        reason = "session-loaded"
    elif name == "README.md":
        reason = "readme"
    elif name in _CONVENTION_FILENAMES or path in _CORE_EXACT_PATHS:
        reason = "convention"
    elif any(path.startswith(prefix) for prefix in _CORE_DIR_PREFIXES):
        reason = "core-directory"
    elif any(part in _TEST_FIXTURE_SEGMENTS for part in p.parts[:-1]):
        reason = "test-or-golden"
    return reason


def infer_issue_kind(path: str, text: str) -> IssueKind:
    if path.startswith(("docs/adrs/", "docs/adr/")):
        return "adr"
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            match = _FRONTMATTER_KIND_RE.search(text[4:end])
            if match and match.group(1).strip().strip("\"'") == "adr":
                return "adr"
    return "documentation"


def extract_doc_title(path: str, text: str) -> str:
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            match = _FRONTMATTER_TITLE_RE.search(text[4:end])
            if match:
                return match.group(1).strip().strip("\"'")
    h1 = _H1_RE.search(text)
    if h1:
        return h1.group(1).strip()
    return PurePosixPath(path).stem


def find_by_path_references(
    doc_paths: Iterable[str],
    non_doc_files: Iterable[tuple[str, str]],
) -> dict[str, tuple[str, ...]]:
    candidates = tuple(doc_paths)
    refs: dict[str, list[str]] = {path: [] for path in candidates}
    for src_path, content in non_doc_files:
        for doc_path in candidates:
            if doc_path in content:
                refs[doc_path].append(src_path)
    return {path: tuple(sorted(set(srcs))) for path, srcs in refs.items() if srcs}


def _classify_doc(
    path: str,
    text: str,
    refs_by_doc: dict[str, tuple[str, ...]],
) -> InventoryEntry:
    pointer_num = is_valid_pointer(text)
    if pointer_num is not None:
        return InventoryEntry(
            path=path,
            classification="pointer",
            reason=f"moved-to-#{pointer_num}",
            pointer_issue=pointer_num,
        )
    core_reason = is_core_path(path)
    if core_reason is not None:
        return InventoryEntry(path=path, classification="core", reason=core_reason)
    if path in refs_by_doc:
        return InventoryEntry(
            path=path,
            classification="core",
            reason="referenced-by-path",
            referenced_by=refs_by_doc[path],
        )
    return InventoryEntry(
        path=path,
        classification="migrate",
        reason="prose-doc",
        issue_kind=infer_issue_kind(path, text),
    )


def build_inventory(tracked_files: Iterable[tuple[str, str]]) -> MigrationInventory:
    files = sorted(tracked_files, key=lambda item: item[0])
    docs = [(p, t) for p, t in files if is_candidate_doc(p)]
    non_docs = [(p, t) for p, t in files if not is_candidate_doc(p)]
    refs_by_doc = find_by_path_references((p for p, _ in docs), non_docs)
    entries = tuple(_classify_doc(p, t, refs_by_doc) for p, t in docs)
    return MigrationInventory(entries=entries)


def _resolve_link_target(source_path: str, target: str) -> str | None:
    if target.startswith(("http://", "https://", "#", "mailto:")):
        return None
    clean = target.split("#", 1)[0].split("?", 1)[0]
    if not clean:
        return None
    if clean.startswith("/"):
        return posixpath.normpath(clean.lstrip("/"))
    src_dir = posixpath.dirname(source_path)
    return posixpath.normpath(posixpath.join(src_dir, clean))


def rewrite_doc_links(
    text: str,
    source_path: str,
    path_to_issue: dict[str, int],
) -> str:
    def _replace(match: re.Match[str]) -> str:
        label, target = match.group(1), match.group(2)
        resolved = _resolve_link_target(source_path, target)
        if resolved is None:
            return match.group(0)
        issue_num = path_to_issue.get(resolved) or path_to_issue.get(target.split("#", 1)[0])
        if issue_num is None:
            return match.group(0)
        return f"[{label}](#{issue_num})"

    return _MD_LINK_RE.sub(_replace, text)


def render_issue_body(path: str, content: str) -> str:
    marker = migrated_from_marker(path)
    if parse_migrated_from(content) == path:
        return content
    return f"{marker}\n\n{content.lstrip()}"


def render_root_index_body(
    repo: str,
    migrated: Sequence[tuple[str, int, IssueKind, str]],
) -> str:
    lines = [
        INDEX_MARKER,
        "",
        f"# Documentation Index ({repo})",
        "",
        "| Path | Kind | Doc |",
        "| :--- | :--- | :--- |",
    ]
    for path, issue_num, kind, title in sorted(migrated, key=lambda item: item[0]):
        lines.append(f"| `{path}` | `{kind}` | #{issue_num} ({title}) |")
    lines.append("")
    return "\n".join(lines)


def check_no_prose_docs(
    tracked_files: Iterable[tuple[str, str]],
) -> tuple[NoProseViolation, ...]:
    inventory = build_inventory(tracked_files)
    violations: list[NoProseViolation] = []
    for entry in inventory.entries:
        if not entry.path.startswith("docs/"):
            continue
        if entry.classification == "migrate":
            violations.append(
                NoProseViolation(
                    path=entry.path,
                    reason=(
                        "non-core prose doc under docs/ must be a one-line pointer (`Moved to #N.`)"
                    ),
                )
            )
    return tuple(violations)
