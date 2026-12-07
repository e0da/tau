"""Outbound IO adapters for CUE validation and filesystem doc loading."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import cast

from tau_gov.domain.docs import GovernedDoc, extract_frontmatter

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
                fm = extract_frontmatter(md.read_text(encoding="utf-8"), rel_path)
                data = validate_and_parse_yaml(fm, schema_file, rel_path)
                deps = data.get("depends_on")
                supersedes = data.get("supersedes")
                deps_list = cast(list[object], deps) if isinstance(deps, list) else []
                sup_list = cast(list[object], supersedes) if isinstance(supersedes, list) else []
                docs.append(
                    GovernedDoc(
                        id=str(data["id"]),
                        kind=str(data["kind"]),
                        status=str(data["status"]),
                        title=str(data["title"]),
                        path=rel_path,
                        depends_on=tuple(str(x) for x in deps_list),
                        supersedes=tuple(str(x) for x in sup_list),
                    )
                )
            except ValueError as err:
                errors.append(str(err))

    return docs, errors
