"""Outbound IO adapters for CUE validation and filesystem doc loading."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import cast

from tau.contracts.docs import GovernedDocRecord
from tau.domain.docs import GovernedDoc, extract_frontmatter

GOVERNED_DIRS = ("adr", "models", "principles", "retros", "specs", "standards", "workflows")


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


def load_governed_docs(root: Path, schema_file: Path) -> tuple[list[GovernedDoc], list[str]]:
    docs_dir = root / "docs"
    docs: list[GovernedDoc] = []
    errors: list[str] = []

    for subdir in GOVERNED_DIRS:
        folder = docs_dir / subdir
        if not folder.is_dir():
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


class FsDocsStore:
    """Filesystem/CUE-backed implementation of the DocsStore contract."""

    def load_governed_docs(
        self, root: Path, schema_file: Path
    ) -> tuple[list[GovernedDocRecord], list[str]]:
        docs, errors = load_governed_docs(root, schema_file)
        records = [
            GovernedDocRecord(
                id=d.id,
                kind=d.kind,
                status=d.status,
                title=d.title,
                path=d.path,
                depends_on=d.depends_on,
                supersedes=d.supersedes,
                evidence=d.evidence,
                missing_evidence=d.missing_evidence,
            )
            for d in docs
        ]
        return records, errors
