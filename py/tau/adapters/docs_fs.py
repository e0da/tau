"""Outbound IO adapters for CUE validation and filesystem doc loading."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from tau.domain.docs import KIND_BY_DIR, GovernedDoc, extract_frontmatter
from tau.domain.glossary import PROSE_DIRS, PROSE_ROOT_FILES


def validate_and_parse_yaml(yaml_text: str, schema_file: Path, rel_path: str) -> dict[str, object]:
    vet = subprocess.run(
        ["cue", "vet", "-c", "-d", "#DocFrontMatter", str(schema_file), "yaml:", "-"],
        input=yaml_text,
        text=True,
        capture_output=True,
        check=False,
    )
    if vet.returncode != 0:
        raise ValueError(f"{rel_path}: schema validation failed:\n{vet.stderr.strip()}")

    exported = subprocess.run(
        ["cue", "export", "yaml:", "-", "--out", "json"],
        input=yaml_text,
        text=True,
        capture_output=True,
        check=True,
    )
    data: dict[str, object] = json.loads(exported.stdout)
    return data


def _as_str_tuple(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(str(x) for x in cast(list[object], raw))


def tracked_texts(root: Path) -> tuple[tuple[str, str], ...]:
    """(path, text) for each file git tracks under root that reads as UTF-8."""
    listed = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"], capture_output=True, text=True, check=True
    ).stdout
    texts: list[tuple[str, str]] = []
    for path in filter(None, listed.split("\0")):
        try:
            texts.append((path, (root / path).read_text(encoding="utf-8")))
        except (UnicodeDecodeError, FileNotFoundError):  # binary, or deleted but not yet staged
            continue
    return tuple(texts)


def load_governed_docs(root: Path, schema_file: Path) -> tuple[list[GovernedDoc], list[str]]:
    docs_dir = root / "docs"
    docs: list[GovernedDoc] = []
    errors: list[str] = []

    for subdir in KIND_BY_DIR:
        folder = docs_dir / subdir
        if not folder.is_dir():
            errors.append(f"docs/{subdir}/ is missing")
            continue
        for md in sorted(folder.rglob("*.md")):
            rel_path = md.relative_to(root).as_posix()
            try:
                raw_text = md.read_text(encoding="utf-8")
                fm = extract_frontmatter(raw_text, rel_path)
                data = validate_and_parse_yaml(fm, schema_file, rel_path)
                evidence = _as_str_tuple(data.get("evidence"))
                missing_evidence = tuple(e for e in evidence if not (root / e).is_file())
                docs.append(
                    GovernedDoc(
                        id=str(data["id"]),
                        kind=str(data["kind"]),
                        status=str(data["status"]),
                        title=str(data["title"]),
                        path=rel_path,
                        depends_on=_as_str_tuple(data.get("depends_on")),
                        supersedes=_as_str_tuple(data.get("supersedes")),
                        evidence=evidence,
                        missing_evidence=missing_evidence,
                    )
                )
            except ValueError as err:
                errors.append(str(err))

    return docs, errors


def read_prose_files(
    root: Path,
    *,
    root_files: Sequence[str] = PROSE_ROOT_FILES,
    dirs: Sequence[str] = PROSE_DIRS,
) -> dict[str, str]:
    """Read repository prose markdown files under `root` keyed by POSIX relative path."""
    files: dict[str, str] = {}
    for name in root_files:
        candidate = root / name
        if candidate.is_file():
            files[name] = candidate.read_text(encoding="utf-8")
    for folder in dirs:
        base = root / folder
        if not base.is_dir():
            continue
        for md in sorted(base.rglob("*.md")):
            rel = md.relative_to(root).as_posix()
            files[rel] = md.read_text(encoding="utf-8")
    return files
