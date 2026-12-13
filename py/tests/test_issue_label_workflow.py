"""Check the event wiring for Tau's issue label sync."""

import json
import subprocess
from pathlib import Path

_WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/issue-label-sync.yml"


def test_issue_label_events_route_to_scoped_reconciliation() -> None:
    output = subprocess.run(
        ["cue", "export", "yaml:", str(_WORKFLOW), "--out", "json"],
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    workflow = json.loads(output.stdout)
    assert workflow["on"] == {
        "issues": {"types": ["opened", "edited", "reopened", "labeled", "unlabeled"]},
        "schedule": [{"cron": "23 8 * * *"}],
    }
    assert workflow["concurrency"] == {
        "group": "issue-label-sync-${{ github.event.issue.number || 'scheduled' }}",
        "cancel-in-progress": False,
    }
    job = workflow["jobs"]["sync"]
    assert job["permissions"] == {"contents": "read", "issues": "write"}
    checkout, _, reconcile, sweep = job["steps"]
    assert reconcile["if"] == "github.event_name == 'issues'"
    assert checkout["with"] == {
        "ref": "${{ github.sha }}",
        "persist-credentials": False,
    }
    assert reconcile["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "ISSUE_NUMBER": "${{ github.event.issue.number }}",
    }
    assert 'tau issue sync "$GITHUB_REPOSITORY" "$ISSUE_NUMBER"' in reconcile["run"]
    assert sweep["if"] == "github.event_name == 'schedule'"
    assert 'tau repo issue-label sync "$GITHUB_REPOSITORY"' in sweep["run"]
