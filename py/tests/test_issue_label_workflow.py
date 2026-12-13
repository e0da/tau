"""Check the wiring for Tau's issue label catalog."""

import json
import subprocess
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]


def _yaml(path: Path):
    output = subprocess.run(
        ["cue", "export", "yaml:", str(path), "--out", "json"],
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    return json.loads(output.stdout)


def test_definition_changes_and_dispatch_reconcile_only_the_catalog() -> None:
    workflow = _yaml(_ROOT / ".github/workflows/issue-label-catalog.yml")
    assert workflow["on"] == {
        "push": {"branches": ["main"], "paths": ["py/tau/templates/issue-labels.json"]},
        "workflow_dispatch": None,
    }
    assert workflow["concurrency"] == {"group": "issue-label-catalog", "cancel-in-progress": False}
    job = workflow["jobs"]["reconcile"]
    assert job["if"] == "github.ref == 'refs/heads/main'"
    assert job["permissions"] == {"contents": "read", "issues": "write"}
    checkout, action = job["steps"]
    assert checkout["with"] == {"ref": "main", "persist-credentials": False}
    assert action["uses"] == "./.github/actions/issue-label-catalog"

    source = "${{ github.action_path }}/../../.."
    catalog = _yaml(_ROOT / ".github/actions/issue-label-catalog/action.yml")
    setup, reconcile = catalog["runs"]["steps"]
    assert setup["with"]["working_directory"] == reconcile["working-directory"] == source
    assert reconcile["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert 'tau repo issue-label sync "$GITHUB_REPOSITORY"' in reconcile["run"]
