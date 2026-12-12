"""Decode issue label declarations and GitHub observations at the boundary."""

import json
import re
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
