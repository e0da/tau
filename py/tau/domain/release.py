"""Pure domain logic for Conventional Commit parsing, SemVer bumping, and tiered release notes."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import total_ordering

_SEMVER_RE = re.compile(
    r"^v?(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)(?:-rc\.(?P<rc>[1-9]\d*))?$"
)
_CLI_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_CC_RE = re.compile(
    r"^(?P<type>feat|fix|refactor|perf|test|docs|ci|build|chore)"
    r"(?:\((?P<scope>[a-z0-9._/-]+)\))?(?P<bang>!)?:\s+(?P<summary>.+)$"
)


@total_ordering
@dataclass(frozen=True)
class SemVer:
    major: int
    minor: int
    patch: int
    rc: int | None = None

    def _sort_key(self) -> tuple[int, int, int, int, int]:
        return (
            self.major,
            self.minor,
            self.patch,
            1 if self.rc is None else 0,
            0 if self.rc is None else self.rc,
        )

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented
        return self._sort_key() < other._sort_key()

    def format(self) -> str:
        base = f"v{self.major}.{self.minor}.{self.patch}"
        return f"{base}-rc.{self.rc}" if self.rc is not None else base

    @classmethod
    def parse(cls, raw: str) -> SemVer:
        match = _SEMVER_RE.match(raw.strip())
        if match is None:
            raise ValueError(f"Invalid SemVer: {raw}")
        rc_raw = match.group("rc")
        return cls(
            major=int(match.group("major")),
            minor=int(match.group("minor")),
            patch=int(match.group("patch")),
            rc=int(rc_raw) if rc_raw is not None else None,
        )


def parse_release_tag(tag: str) -> tuple[str, SemVer]:
    """Parse a release tag formatted as '<cli>/vX.Y.Z' or '<cli>/vX.Y.Z-rc.N' into (cli, SemVer)."""
    if tag != tag.strip() or any(not ch.isprintable() for ch in tag):
        raise ValueError(f"Invalid release tag (expected '<cli>/vX.Y.Z[-rc.N]'): {tag!r}")
    cli, sep, ver_part = tag.partition("/v")
    if not sep or not _CLI_NAME_RE.match(cli):
        raise ValueError(f"Invalid release tag (expected '<cli>/vX.Y.Z[-rc.N]'): {tag!r}")
    try:
        version = SemVer.parse(f"v{ver_part}")
    except ValueError as err:
        raise ValueError(f"Invalid release tag (expected '<cli>/vX.Y.Z[-rc.N]'): {tag!r}") from err
    if tag != f"{cli}/{version.format()}":
        raise ValueError(f"Invalid release tag (expected '<cli>/vX.Y.Z[-rc.N]'): {tag!r}")
    return cli, version


def is_prerelease_tag(tag: str) -> bool:
    """Return True iff `tag` is a valid release tag with a `-rc.N` pre-release suffix."""
    _, version = parse_release_tag(tag)
    return version.rc is not None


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
    if current.rc is not None:
        return SemVer(current.major, current.minor, current.patch), "promote"
    if any(c.breaking for c in commits):
        result = (SemVer(current.major + 1, 0, 0), "major")
    elif any(c.commit_type == "feat" for c in commits):
        result = (SemVer(current.major, current.minor + 1, 0), "minor")
    else:
        result = (SemVer(current.major, current.minor, current.patch + 1), "patch")
    return result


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


@dataclass(frozen=True)
class ReleasePlan:
    """Structured release plan for a single CLI package."""

    package: str
    current_version: SemVer | None
    next_version: SemVer
    tag: str
    bump: str
    notes: str
    commit_count: int
    has_changes: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "package": self.package,
            "current_version": self.current_version.format() if self.current_version else None,
            "next_version": self.next_version.format(),
            "tag": self.tag,
            "bump": self.bump,
            "has_changes": self.has_changes,
            "commit_count": self.commit_count,
            "notes": self.notes,
        }


def compute_release_plan(
    package: str,
    tags: Iterable[str],
    commits: list[CommitEntry],
    *,
    for_tag: str | None = None,
) -> ReleasePlan:
    """Compute a structured ReleasePlan from existing tags and conventional commits."""
    latest = latest_tag(tags, package, exclude=for_tag)
    current_ver = latest[1] if latest else None
    if for_tag is not None:
        tag_pkg, next_ver = parse_release_tag(for_tag)
        if tag_pkg != package:
            raise ValueError(f"Tag {for_tag!r} targets package {tag_pkg!r}, expected {package!r}")
        _, bump = compute_next_version(current_ver, commits)
    else:
        next_ver, bump = compute_next_version(current_ver, commits)
    tag = f"{package}/{next_ver.format()}"
    notes = render_release_notes(package, next_ver, bump, commits)
    return ReleasePlan(
        package=package,
        current_version=current_ver,
        next_version=next_ver,
        tag=tag,
        bump=bump,
        notes=notes,
        commit_count=len(commits),
        has_changes=bool(commits),
    )


def validate_release_target(package: str, valid_packages: Iterable[str]) -> None:
    """Reject unknown CLI release targets before any build or GitHub API call."""
    allowed = sorted(set(valid_packages))
    if package not in allowed:
        raise ValueError(f"Unknown CLI target: {package!r} (expected one of {allowed})")


def check_tag_monotonic(tag: str, existing_tags: Iterable[str]) -> tuple[str, SemVer]:
    """Verify `tag` is valid, not a duplicate, and strictly greater than the latest tag."""
    package, version = parse_release_tag(tag)
    existing = tuple(existing_tags)
    if tag.strip() in existing:
        raise ValueError(f"Release tag already exists: {tag!r}")
    latest = latest_tag(existing, package, exclude=None)
    if latest is not None and version <= latest[1]:
        raise ValueError(f"Release tag {tag!r} is not strictly greater than latest {latest[0]!r}")
    return package, version


def _render_section(heading: str, commits: list[CommitEntry]) -> list[str]:
    if not commits:
        return [f"## {heading}", "", "- No conventional commits recorded.", ""]
    out = [f"## {heading}", ""]
    for c in commits:
        prefix = f"{c.commit_type}!" if c.breaking else c.commit_type
        out.append(f"- **{prefix}:** {c.summary}")
    out.append("")
    return out
