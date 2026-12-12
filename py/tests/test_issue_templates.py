"""Keep GitHub filing templates aligned with Tau's typed issue path."""

import json
import subprocess
from pathlib import Path

from tau.adapters.issue_label import declarations
from tau.domain.docs import extract_frontmatter
from tau.domain.issue import ISSUE_KINDS, declared_kind

_TEMPLATES = Path(__file__).resolve().parents[2] / ".github/ISSUE_TEMPLATE"


def test_github_issue_templates_match_declared_kinds_and_labels() -> None:
    kinds: set[str] = set()
    provisioned = {label.name for label in declarations()}
    for template in sorted(_TEMPLATES.glob("*.md")):
        text = template.read_text(encoding="utf-8")
        header = extract_frontmatter(text, template.name)
        output = subprocess.run(
            ["cue", "export", "yaml:", "-", "--out", "json"],
            input=header,
            text=True,
            capture_output=True,
            check=True,
            timeout=30,
        )
        metadata = json.loads(output.stdout)
        kind = declared_kind(text.removeprefix(f"---\n{header}---\n"))
        assert kind is not None, template.name
        assert metadata["labels"] == kind, template.name
        assert kind in provisioned, template.name
        assert kind not in kinds, template.name
        assert len(metadata["name"]) >= 4 and metadata["about"], template.name
        kinds.add(kind)
    assert kinds == ISSUE_KINDS
