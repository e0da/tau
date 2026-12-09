"""Outbound adapter to fetch recent CI telemetry JSONL artifacts via GitHub CLI."""

from __future__ import annotations

import io
import json
import subprocess
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from tau.adapters.config import config, subprocess_env
from tau.contracts.ci import TelemetryRecord
from tau.domain.ci_stats import CITelemetryEvent


def emit_telemetry_event(root: Path, start_ms: int, output_path: Path) -> Path:
    duration_ms = max(0, int(time.time() * 1000) - start_ms)
    payload = {
        "schema_version": "1.0.0",
        "run_id": config.get("ci.run.id"),
        "repo": config.get("ci.run.repo"),
        "workflow": config.get("ci.run.workflow"),
        "job": config.get("ci.run.job"),
        "tier": config.get("ci.run.tier"),
        "commit_sha": config.get("ci.run.commit_sha"),
        "outcome": config.get("ci.run.outcome"),
        "duration_ms": duration_ms,
        "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
    schema_file = root / "schemas" / "ci-telemetry.cue"
    subprocess.run(
        [
            "cue",
            "vet",
            "-c",
            "-d",
            "#CITelemetryEvent",
            str(schema_file),
            "json:",
            str(output_path),
        ],
        check=True,
    )
    return output_path


def fetch_recent_telemetry(repo: str, limit: int) -> list[CITelemetryEvent]:
    gh_env = subprocess_env({"NO_COLOR": "1", "GH_FORCE_TTY": "false"})
    listing = subprocess.run(
        ["gh", "api", f"repos/{repo}/actions/artifacts?per_page={limit}"],
        text=True,
        capture_output=True,
        env=gh_env,
        check=True,
    )
    payload = json.loads(listing.stdout)
    urls = [
        str(a["archive_download_url"])
        for a in payload.get("artifacts", [])
        if str(a.get("name", "")).startswith("ci-telemetry-") and not a.get("expired", False)
    ]
    return [event for url in urls for event in _artifact_events(url)]


def _artifact_events(url: str) -> list[CITelemetryEvent]:
    """Every telemetry event in one downloaded artifact's JSONL files."""
    raw = subprocess.run(["gh", "api", url], capture_output=True, check=True)
    with zipfile.ZipFile(io.BytesIO(raw.stdout)) as zf:
        lines = [
            line
            for name in zf.namelist()
            if name.endswith(".jsonl")
            for line in zf.read(name).decode("utf-8").splitlines()
            if line.strip()
        ]
    return [_event(json.loads(line)) for line in lines]


def _event(d: dict[str, object]) -> CITelemetryEvent:
    return CITelemetryEvent(
        run_id=str(d["run_id"]),
        workflow=str(d["workflow"]),
        job=str(d["job"]),
        tier=str(d["tier"]),
        outcome=str(d["outcome"]),
        duration_ms=int(str(d["duration_ms"])),
        timestamp=str(d["timestamp"]),
    )


class GhTelemetryPort:
    """GitHub CLI-backed implementation of the TelemetryPort contract."""

    def fetch_recent_telemetry(self, repo: str, limit: int) -> list[TelemetryRecord]:
        return [
            TelemetryRecord(
                run_id=e.run_id,
                workflow=e.workflow,
                job=e.job,
                tier=e.tier,
                outcome=e.outcome,
                duration_ms=e.duration_ms,
                timestamp=e.timestamp,
            )
            for e in fetch_recent_telemetry(repo, limit)
        ]

    def emit_telemetry_event(self, root: Path, start_ms: int, output_path: Path) -> Path:
        return emit_telemetry_event(root, start_ms, output_path)
