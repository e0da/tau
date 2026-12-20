"""Reusable Quint ITF (.itf.json) trace loader and runner for behavioral replay."""

from __future__ import annotations

import json
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast


@dataclass(frozen=True, slots=True)
class ItfTrace:
    """Parsed and unwrapped Quint Informal Trace Format (ITF) trace."""

    meta: dict[str, Any]
    vars: tuple[str, ...]
    states: tuple[dict[str, Any], ...]


def _unwrap_map(entries: list[Any]) -> dict[Any, Any] | list[tuple[Any, Any]]:
    pairs = [(unwrap_itf_value(pair[0]), unwrap_itf_value(pair[1])) for pair in entries]
    try:
        return dict(pairs)
    except TypeError:
        return pairs


def _unwrap_set(items: list[Any]) -> list[Any]:
    return [unwrap_itf_value(item) for item in items]


def _unwrap_tup(items: list[Any]) -> tuple[Any, ...]:
    return tuple(unwrap_itf_value(item) for item in items)


def _unwrap_dict(raw: dict[str, Any]) -> Any:
    for tag, handler in _TAG_HANDLERS.items():
        if tag in raw:
            return handler(raw[tag])
    return {key: unwrap_itf_value(val) for key, val in raw.items()}


def unwrap_itf_value(value: Any) -> Any:
    """Recursively unwrap ITF tagged values into native Python data structures."""
    if isinstance(value, dict):
        return _unwrap_dict(cast(dict[str, Any], value))
    if isinstance(value, list):
        return [unwrap_itf_value(item) for item in cast(list[Any], value)]
    return value


_TAG_HANDLERS: dict[str, Any] = {
    "#bigint": int,
    "#set": _unwrap_set,
    "#tup": _unwrap_tup,
    "#map": _unwrap_map,
    "#variant": unwrap_itf_value,
}


def load_itf_trace(path: Path | str) -> ItfTrace:
    """Load and unwrap a Quint ``.itf.json`` trace file."""
    raw_obj: object = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw_obj, dict):
        raise ValueError(f"ITF trace root must be a JSON object: {path}")
    raw = cast(dict[str, Any], raw_obj)

    meta_raw = raw.get("#meta", {})
    vars_raw = raw.get("vars", [])
    states_raw = raw.get("states", [])

    states: list[dict[str, Any]] = []
    for raw_state in cast(list[dict[str, Any]], states_raw):
        state = {key: unwrap_itf_value(val) for key, val in raw_state.items() if key != "#meta"}
        states.append(state)

    return ItfTrace(
        meta=dict(cast(dict[str, Any], meta_raw)),
        vars=tuple(str(v) for v in cast(list[Any], vars_raw)),
        states=tuple(states),
    )


def _invoke_quint(
    qnt_path: Path,
    target_out: Path,
    *,
    max_samples: int,
    max_steps: int,
    seed: int,
) -> ItfTrace:
    cmd = [
        "quint",
        "run",
        "--backend=rust",
        f"--out-itf={target_out}",
        f"--max-samples={max_samples}",
        f"--max-steps={max_steps}",
        f"--seed={seed}",
        str(qnt_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(
            f"quint run failed (exit {result.returncode}) for {qnt_path}:\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return load_itf_trace(target_out)


def run_quint_itf(
    qnt_path: Path | str,
    *,
    max_samples: int = 5,
    max_steps: int = 10,
    seed: int = 42,
    out_path: Path | str | None = None,
) -> ItfTrace:
    """Run ``quint run --backend=rust --out-itf=...`` and return the parsed ITF trace."""
    qnt = Path(qnt_path)
    if out_path is not None:
        return _invoke_quint(
            qnt,
            Path(out_path),
            max_samples=max_samples,
            max_steps=max_steps,
            seed=seed,
        )
    with tempfile.TemporaryDirectory(prefix="tau-itf-") as tmpdir:
        return _invoke_quint(
            qnt,
            Path(tmpdir) / "trace.itf.json",
            max_samples=max_samples,
            max_steps=max_steps,
            seed=seed,
        )
