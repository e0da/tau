"""Pure domain logic for Conventional Commit parsing, SemVer bumping, and tiered release notes."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

_SEMVER_RE = re.compile(r"^v?(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)$")
_CC_RE = re.compile(
    r"^(?P<type>feat|fix|refactor|perf|test|docs|ci|build|chore)"
    r"(?:\((?P<scope>[a-z0-9._/-]+)\))?(?P<bang>!)?:\s+(?P<summary>.+)$"
)


@dataclass(frozen=True, order=True)
class SemVer:
    major: int
    minor: int
    patch: int

    def format(self) -> str:
        return f"v{self.major}.{self.minor}.{self.patch}"

    @classmethod
    def parse(cls, raw: str) -> SemVer:
        match = _SEMVER_RE.match(raw.strip())
        if match is None:
            raise ValueError(f"Invalid SemVer: {raw}")
        return cls(
            major=int(match.group("major")),
            minor=int(match.group("minor")),
            patch=int(match.group("patch")),
        )


def parse_release_tag(tag: str) -> tuple[str, SemVer]:
    """Parse a release tag formatted as '<cli>/vX.Y.Z' into (cli, SemVer)."""
    cli, sep, ver_part = tag.strip().partition("/v")
    if not sep or not cli:
        raise ValueError(f"Invalid release tag (expected '<cli>/vX.Y.Z'): {tag!r}")
    try:
        version = SemVer.parse(f"v{ver_part}")
    except ValueError as err:
        raise ValueError(f"Invalid release tag (expected '<cli>/vX.Y.Z'): {tag!r}") from err
    return cli, version


def latest_tag(
    tags: Iterable[str], package: str, *, exclude: str | None
) -> tuple[str, SemVer] | None:
    """The highest `<package>/vX.Y.Z` tag and its version, leaving out `exclude` and any tag
    whose version isn't SemVer."""
    found: list[tuple[SemVer, str]] = []
    for tag in tags:
        if tag == exclude or not tag.startswith(f"{package}/v"):
            continue
        try:
            found.append((SemVer.parse(tag.removeprefix(f"{package}/")), tag))
        except ValueError:
            continue
    if not found:
        return None
    version, tag = max(found, key=lambda item: item[0])
    return tag, version


@dataclass(frozen=True)
class CommitEntry:
    commit_type: str
    scope: str | None
    summary: str
    breaking: bool


def parse_commit(subject: str, body: str = "") -> CommitEntry | None:
    match = _CC_RE.match(subject.strip())
    if match is None:
        return None
    breaking = bool(match.group("bang")) or "BREAKING CHANGE:" in body
    return CommitEntry(
        commit_type=match.group("type"),
        scope=match.group("scope"),
        summary=match.group("summary"),
        breaking=breaking,
    )


def compute_next_version(current: SemVer | None, commits: list[CommitEntry]) -> tuple[SemVer, str]:
    if current is None:
        return SemVer(0, 1, 0), "initial"
    if any(c.breaking for c in commits):
        return SemVer(current.major + 1, 0, 0), "major"
    if any(c.commit_type == "feat" for c in commits):
        return SemVer(current.major, current.minor + 1, 0), "minor"
    return SemVer(current.major, current.minor, current.patch + 1), "patch"


def render_release_notes(
    package: str,
    next_ver: SemVer,
    bump: str,
    since_patch: list[CommitEntry],
    since_minor: list[CommitEntry] | None = None,
    since_major: list[CommitEntry] | None = None,
) -> str:
    lines = [f"# {package} {next_ver.format()} ({bump})", ""]
    lines.extend(_render_section("Changes since last release", since_patch))
    if bump in ("minor", "major") and since_minor:
        lines.extend(_render_section("Rollup since last minor", since_minor))
    if bump == "major" and since_major:
        lines.extend(_render_section("Rollup since last major", since_major))
    return "\n".join(lines).rstrip() + "\n"


def _render_section(heading: str, commits: list[CommitEntry]) -> list[str]:
    if not commits:
        return [f"## {heading}", "", "- No conventional commits recorded.", ""]
    out = [f"## {heading}", ""]
    for c in commits:
        prefix = f"{c.commit_type}!" if c.breaking else c.commit_type
        out.append(f"- **{prefix}:** {c.summary}")
    out.append("")
    return out
