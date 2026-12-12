"""Decode issue label declarations and GitHub observations at the boundary."""

import json
import re
from pathlib import Path
from typing import cast

from tau.adapters.templates import load_template
from tau.contracts.forge import IssueLabel, IssueLabelError


def decode_label(value: object) -> IssueLabel:
    if not isinstance(value, dict):
        raise IssueLabelError("Expected an issue label object.")
    entry = cast(dict[str, object], value)
    name, color, description = entry.get("name"), entry.get("color"), entry.get("description")
    if not isinstance(name, str) or not name.strip():
        raise IssueLabelError("Expected a nonempty issue label name.")
    if not isinstance(color, str) or re.fullmatch(r"[0-9a-fA-F]{6}", color) is None:
        raise IssueLabelError(f"Expected a six-digit RGB color for issue label {name!r}.")
    if description is not None and not isinstance(description, str):
        raise IssueLabelError(f"Expected a description for issue label {name!r}.")
    return IssueLabel(name, color.lower(), description or "")


def declarations() -> tuple[IssueLabel, ...]:
    data: object = json.loads(load_template("issue-labels.json"))
    if not isinstance(data, list):
        raise IssueLabelError("Expected an array of issue label declarations.")
    return tuple(decode_label(entry) for entry in cast(list[object], data))


def read_plan(path: Path) -> dict[str, object]:
    try:
        data: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise IssueLabelError(f"Cannot read label plan {path}: {err}") from err
    if not isinstance(data, dict):
        raise IssueLabelError("Expected a JSON object for the saved label plan.")
    return cast(dict[str, object], data)


def read_issue_body(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as err:
        raise IssueLabelError(f"Cannot read issue body {path}: {err}") from err
