"""Outbound git adapter for package-scoped tags and commit history."""

from __future__ import annotations

import subprocess
from pathlib import Path

from tau.domain.release import CommitEntry, SemVer, parse_commit


def latest_package_tag(
    root: Path, package: str, *, exclude_tag: str | None = None
) -> tuple[str, SemVer] | None:
    prefix = f"{package}/v"
    result = subprocess.run(
        ["git", "tag", "--list", f"{prefix}*"],
        cwd=root,
        text=True,
        capture_output=True,
        check=True,
    )
    parsed: list[tuple[SemVer, str]] = []
    for line in result.stdout.splitlines():
        tag = line.strip()
        if not tag.startswith(prefix) or tag == exclude_tag:
            continue
        ver_str = tag.removeprefix(f"{package}/")
        try:
            parsed.append((SemVer.parse(ver_str), tag))
        except ValueError:
            continue
    if not parsed:
        return None
    ver, tag = max(parsed, key=lambda item: item[0])
    return tag, ver


def commits_since(root: Path, since_tag: str | None, package_path: str) -> list[CommitEntry]:
    rev_range = f"{since_tag}..HEAD" if since_tag is not None else "HEAD"
    result = subprocess.run(
        ["git", "log", rev_range, "--format=%s%x1f%b%x1e", "--", package_path],
        cwd=root,
        text=True,
        capture_output=True,
        check=True,
    )
    entries: list[CommitEntry] = []
    for record in result.stdout.split("\x1e"):
        if not record.strip():
            continue
        subject, _, body = record.partition("\x1f")
        parsed = parse_commit(subject, body)
        if parsed is not None:
            entries.append(parsed)
    return entries


class GitReleasePort:
    """Git-backed implementation of the ReleaseGit contract port."""

    def latest_package_tag(
        self, root: Path, package: str, *, exclude_tag: str | None = None
    ) -> tuple[str, str] | None:
        found = latest_package_tag(root, package, exclude_tag=exclude_tag)
        return (found[0], str(found[1])) if found is not None else None

    def commits_since(
        self, root: Path, since_tag: str | None, package_path: str
    ) -> list[tuple[str, str]]:
        entries = commits_since(root, since_tag, package_path)
        return [
            (
                f"{e.commit_type}{f'({e.scope})' if e.scope else ''}"
                f"{'!' if e.breaking else ''}: {e.summary}",
                "BREAKING CHANGE: yes" if e.breaking else "",
            )
            for e in entries
        ]
