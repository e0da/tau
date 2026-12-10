"""TEP-0004's burn-down: the contract and layout counts of one checkout, against its base.

Report only (TEP-0004, "Rollout"): it never fails a build. The checks become required when both
counts reach zero. Until then CI prints the counts on every pull request and warns when one rises.
"""

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

import grimp

from tau_dev.architecture import breaks, load
from tau_dev.layout import problems

REGISTRY = "schemas/generated/architecture.json"
ROOT = "tau"
NAMES = {"contract": "Contract breaks", "layout": "Layout problems"}


@dataclass(frozen=True)
class Counts:
    contract: int
    layout: int


def _measured(root: Path) -> Counts:
    # The checkout's package must shadow the one installed with these tools, so this runs in its
    # own process and grimp's cache, keyed by module name, stays off.
    sys.path.insert(0, str(root / "py"))
    registry = json.loads((root / REGISTRY).read_text(encoding="utf-8"))
    graph = grimp.build_graph(ROOT, include_external_packages=True, cache_dir=None)
    return Counts(
        contract=len(breaks(load(registry, ROOT), graph)),
        layout=len(problems(registry, root / "py" / ROOT)),
    )


def _tools(root: Path) -> str | None:
    """The checkout's own development package: the one holding its copy of this module."""
    found = sorted(path.parent.name for path in (root / "py").glob(f"*/{Path(__file__).name}"))
    if len(found) > 1:
        raise ValueError(f"{root} has more than one development package: {', '.join(found)}")
    return found[0] if found else None


def measure(root: Path) -> Counts | None:
    """The counts of one checkout by its own checker and registry, so a base whose folders or tools
    were since renamed is judged by the rules it had then. None when it has neither to judge by."""
    tools = _tools(root)
    if tools is None or not (root / REGISTRY).is_file():
        return None
    child = [sys.executable, "-m", f"{tools}.burndown", "--measure", str(root.resolve())]
    paths = [str((root / "py").resolve()), os.environ.get("PYTHONPATH", "")]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, paths))}
    done = subprocess.run(child, check=True, stdout=subprocess.PIPE, cwd=root / "py", env=env)
    return Counts(**json.loads(done.stdout))


def report(head: Counts, base: Counts | None) -> tuple[str, list[str]]:
    """A Markdown table of both counts against the base, and a warning for each that rose."""
    rows = [
        "### TEP-0004 burn-down",
        "",
        "Report only: the checks become required when both counts reach zero.",
        "",
        "| Count | This change | Base | Change |",
        "| --- | ---: | ---: | ---: |",
    ]
    warnings: list[str] = []
    for field, name in NAMES.items():
        now = getattr(head, field)
        if base is None:
            rows.append(f"| {name} | {now} | not measured |  |")
            continue
        then = getattr(base, field)
        change = f"{now - then:+d}" if now != then else "0"
        rows.append(f"| {name} | {now} | {then} | {change} |")
        if now > then:
            warnings.append(
                f"::warning title=TEP-0004 burn-down::{name.lower()} rose from {then} to {now}"
            )
    return "\n".join(rows) + "\n", warnings


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--head", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--base", type=Path)
    parser.add_argument("--summary", type=Path)
    parser.add_argument(
        "--report", action="store_true", help="print the counts and never fail on them"
    )
    parser.add_argument("--measure", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.measure:
        print(json.dumps(asdict(_measured(args.measure))))
        return 0
    head = measure(args.head)
    if head is None:
        raise SystemExit(f"{args.head} has no {REGISTRY}")
    table, warnings = report(head, measure(args.base) if args.base else None)
    print(table, *warnings, sep="\n")
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as summary:
            summary.write(table)
    return 0 if args.report or head == Counts(contract=0, layout=0) else 1


if __name__ == "__main__":
    raise SystemExit(main())
