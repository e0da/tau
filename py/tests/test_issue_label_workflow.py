"""Check the event wiring for Tau's issue label sync."""

import json
import subprocess
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_WORKFLOW = _ROOT / ".github/workflows/issue-label-sync.yml"
_ACTION = _ROOT / ".github/actions/issue-label-sync/action.yml"


def _yaml(path: Path):
    output = subprocess.run(
        ["cue", "export", "yaml:", str(path), "--out", "json"],
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    return json.loads(output.stdout)


def test_issue_label_events_route_to_scoped_reconciliation() -> None:
    workflow = _yaml(_WORKFLOW)
    assert workflow["on"] == {
        "issues": {"types": ["opened", "edited", "reopened", "labeled", "unlabeled"]},
        "schedule": [{"cron": "23 8 * * *"}],
    }
    assert workflow["concurrency"] == {"group": "issue-label-sync", "cancel-in-progress": False}
    job = workflow["jobs"]["sync"]
    assert job["permissions"] == {"contents": "read", "issues": "write"}
    checkout, action = job["steps"]
    assert checkout["with"] == {
        "ref": "${{ github.sha }}",
        "persist-credentials": False,
    }
    assert action["uses"] == "./.github/actions/issue-label-sync"


def test_shared_action_runs_tau_code_against_the_caller_repository() -> None:
    action = _yaml(_ACTION)
    assert action["runs"]["using"] == "composite"
    setup, reconcile, sweep = action["runs"]["steps"]
    source = "${{ github.action_path }}/../../.."
    assert setup["with"]["working_directory"] == source
    assert reconcile["working-directory"] == sweep["working-directory"] == source
    assert (_ACTION.parent / "../../.." / "py/pyproject.toml").is_file()
    assert reconcile["if"] == "github.event_name == 'issues'"
    assert reconcile["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "ISSUE_NUMBER": "${{ github.event.issue.number }}",
    }
    assert 'tau issue sync "$GITHUB_REPOSITORY" "$ISSUE_NUMBER"' in reconcile["run"]
    assert sweep["if"] == "github.event_name == 'schedule'"
    assert 'tau repo issue-label sync "$GITHUB_REPOSITORY"' in sweep["run"]
