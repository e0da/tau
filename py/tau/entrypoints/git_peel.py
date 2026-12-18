"""Thin `git-peel` wrapper delegating directly to `tau git peel`.

Establishes the `git-<foo>` -> `tau git <foo>` wrapper pattern so `git peel ...`
invokes `tau git peel ...` without duplicating CLI or domain logic.
"""

from __future__ import annotations

import sys

from tau.composition import exec_tau_git


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    raise SystemExit(exec_tau_git("peel", args))


if __name__ == "__main__":
    main()
