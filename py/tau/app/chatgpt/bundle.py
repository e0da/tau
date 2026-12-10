"""`chatgpt.bundle`: an immutable directory holding one exported conversation."""

from __future__ import annotations

from pathlib import Path

from tau.adapters.cdp import default_output_dir
from tau.adapters.chatgpt_bundle import bundle_from_capture_file
from tau.contracts.chatgpt import ExportResult


def create(
    capture_json: Path,
    *,
    out_dir: Path | None = None,
    force: bool = False,
) -> ExportResult:
    """Offline re-bundle a saved capture.json into an immutable bundle directory."""
    resolved_out = out_dir.expanduser() if out_dir is not None else default_output_dir()
    bundle_path, manifest = bundle_from_capture_file(
        capture_json.expanduser(), resolved_out, force=force
    )
    return ExportResult(bundle_path=bundle_path, manifest=manifest)
