"""Resource-oriented PR flow bottleneck reporting (`flow.report`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from tau.domain.pr_provenance import (
    FlowReport,
    PrSnapshot,
    compute_flow_report,
    render_flow_report_markdown,
)


def report(snapshots_dir: Path) -> FlowReport:
    """Load saved PR snapshot JSON files from a directory and compute flow metrics."""
    if not snapshots_dir.exists() or not snapshots_dir.is_dir():
        raise FileNotFoundError(
            f"Snapshots directory does not exist or is not a directory: {snapshots_dir}"
        )
    snapshots: list[PrSnapshot] = []
    for path in sorted(snapshots_dir.glob("*.json")):
        raw = cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))
        snapshots.append(PrSnapshot.from_dict(raw))
    return compute_flow_report(snapshots)


def render(snapshots_dir: Path) -> str:
    """Load saved PR snapshots and render the stage bottleneck table as Markdown."""
    return render_flow_report_markdown(report(snapshots_dir))
