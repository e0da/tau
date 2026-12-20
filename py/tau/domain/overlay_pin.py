"""Pure domain parser, consistency checker, and atomic rewriter for overlay e0da/tau pins."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from tau.domain.release import parse_release_tag

_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_WORKFLOW_USES_RE = re.compile(
    r"^(?P<prefix>\s*(?:-\s*)?uses:\s*['\"]?e0da/tau/(?P<path>[^@\s'\"]+)@)"
    r"(?P<ref>[^\s#'\"]+)(?P<quote>['\"]?)"
    r"(?P<trailing>[ \t]*#(?P<comment>.*))?$"
)
_PYPROJECT_GIT_URL_RE = re.compile(
    r"(?P<prefix>git\+https://github\.com/e0da/tau\.git@)"
    r"(?P<ref>[^'\"\s#]+)"
    r"(?P<suffix>#[^'\"\s]*)?"
)
_TOML_SECTION_RE = re.compile(r"^\s*\[(?P<name>[^\]]+)\]\s*(?:#.*)?$")
_UV_INLINE_RE = re.compile(
    r"(?P<before>.*?https://github\.com/e0da/tau\.git['\"][^}\n]*?\b)"
    r"(?P<key>rev|tag)(?P<eq>\s*=\s*)(?P<quote>['\"])(?P<ref>[^'\"]+)(?P=quote)"
    r"(?P<after>.*)"
)
_UV_KEY_RE = re.compile(
    r"^(?P<indent>\s*)(?P<key>rev|tag)(?P<eq>\s*=\s*)(?P<quote>['\"])(?P<ref>[^'\"]+)(?P=quote)(?P<after>.*)$"
)
_TAU_GIT_LINE_RE = re.compile(r"""git\s*=\s*['"]https://github\.com/e0da/tau\.git['"]""")


def is_full_sha(ref: str) -> bool:
    """Return True iff `ref` is a 40-character lowercase hexadecimal commit SHA."""
    return bool(_SHA_RE.match(ref))


_LS_REMOTE_COLUMNS = 2


def parse_ls_remote_tag_sha(output: str, tag: str) -> str | None:
    """Resolve a 40-char commit SHA from `git ls-remote` output for `tag`.

    Prefers the dereferenced annotated-tag commit (`refs/tags/<tag>^{}`) over
    the direct ref (`refs/tags/<tag>`).
    """
    peeled: str | None = None
    direct: str | None = None
    peeled_ref = f"refs/tags/{tag}^{{}}"
    direct_ref = f"refs/tags/{tag}"
    for raw_line in output.splitlines():
        parts = raw_line.strip().split()
        if len(parts) != _LS_REMOTE_COLUMNS:
            continue
        sha, ref = parts
        if not is_full_sha(sha):
            continue
        if ref == peeled_ref:
            peeled = sha
        elif ref == direct_ref:
            direct = sha
    return peeled or direct


@dataclass(frozen=True)
class PinReference:
    """One `e0da/tau` pin discovered in an overlay file."""

    file: str
    line: int
    kind: Literal["workflow", "pyproject"]
    ref: str
    comment_tag: str | None = None


@dataclass(frozen=True)
class PinCheckResult:
    """Result of checking single-pin consistency across an overlay."""

    ok: bool
    pins: tuple[PinReference, ...]
    workflow_sha: str | None
    workflow_tag: str | None
    errors: tuple[str, ...]


def _is_workflow_path(path: str) -> bool:
    normalized = path.replace("\\", "/")
    return (
        normalized.startswith(".github/workflows/") or "/.github/workflows/" in normalized
    ) and normalized.endswith((".yml", ".yaml"))


def _is_pyproject_path(path: str) -> bool:
    normalized = path.replace("\\", "/")
    return normalized == "pyproject.toml" or normalized.endswith("/pyproject.toml")


def _extract_comment_tag(comment: str | None) -> str | None:
    if comment is None:
        return None
    stripped = comment.strip()
    if not stripped:
        return None
    return stripped.split()[0]


def _tau_uv_sections(lines: list[str]) -> set[str]:
    """Return `[tool.uv.sources...]` section names that declare git = e0da/tau.git."""
    current: str | None = None
    matched: set[str] = set()
    for line in lines:
        sec = _TOML_SECTION_RE.match(line)
        if sec is not None:
            current = sec.group("name").strip()
            continue
        if (
            current is not None
            and current.startswith("tool.uv.sources")
            and _TAU_GIT_LINE_RE.search(line)
        ):
            matched.add(current)
    return matched


def _extract_workflow_pins(path: str, text: str) -> list[PinReference]:
    pins: list[PinReference] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        match = _WORKFLOW_USES_RE.match(line)
        if match is None:
            continue
        pins.append(
            PinReference(
                file=path,
                line=lineno,
                kind="workflow",
                ref=match.group("ref"),
                comment_tag=_extract_comment_tag(match.group("comment")),
            )
        )
    return pins


def _extract_pyproject_pins(path: str, text: str) -> list[PinReference]:
    lines = text.splitlines()
    tau_sections = _tau_uv_sections(lines)
    pins: list[PinReference] = []
    current_section: str | None = None
    for lineno, line in enumerate(lines, start=1):
        sec = _TOML_SECTION_RE.match(line)
        if sec is not None:
            current_section = sec.group("name").strip()
            continue
        for match in _PYPROJECT_GIT_URL_RE.finditer(line):
            pins.append(
                PinReference(
                    file=path,
                    line=lineno,
                    kind="pyproject",
                    ref=match.group("ref"),
                )
            )
        inline = _UV_INLINE_RE.match(line)
        if inline is not None:
            pins.append(
                PinReference(
                    file=path,
                    line=lineno,
                    kind="pyproject",
                    ref=inline.group("ref"),
                )
            )
            continue
        if current_section in tau_sections:
            kv = _UV_KEY_RE.match(line)
            if kv is not None:
                pins.append(
                    PinReference(
                        file=path,
                        line=lineno,
                        kind="pyproject",
                        ref=kv.group("ref"),
                    )
                )
    return pins


def extract_overlay_pins(files: Mapping[str, str]) -> tuple[PinReference, ...]:
    """Extract all `e0da/tau` pin references from overlay workflow and pyproject files."""
    pins: list[PinReference] = []
    for path in sorted(files):
        text = files[path]
        if _is_workflow_path(path):
            pins.extend(_extract_workflow_pins(path, text))
        elif _is_pyproject_path(path):
            pins.extend(_extract_pyproject_pins(path, text))
    return tuple(pins)


def _check_workflow_pins(
    wf_pins: list[PinReference],
) -> tuple[str | None, str | None, list[str]]:
    errors: list[str] = []
    valid_shas: set[str] = set()
    tags: set[str] = set()
    for p in wf_pins:
        if not is_full_sha(p.ref):
            errors.append(
                f"{p.file}:{p.line}: workflow pin {p.ref!r} must be a 40-char lowercase hex SHA"
            )
        else:
            valid_shas.add(p.ref)
        if p.comment_tag is not None:
            tags.add(p.comment_tag)

    workflow_sha: str | None = None
    if len(valid_shas) > 1:
        errors.append(f"Workflow e0da/tau pins disagree on SHA: {', '.join(sorted(valid_shas))}")
    elif len(valid_shas) == 1:
        workflow_sha = next(iter(valid_shas))

    workflow_tag: str | None = None
    if len(tags) > 1:
        errors.append(f"Workflow e0da/tau pin comments disagree on tag: {', '.join(sorted(tags))}")
    elif len(tags) == 1:
        workflow_tag = next(iter(tags))

    return workflow_sha, workflow_tag, errors


def _check_pyproject_against_workflow(
    py_pins: list[PinReference],
    workflow_sha: str,
    workflow_tag: str | None,
    tag_sha_map: Mapping[str, str] | None,
) -> list[str]:
    errors: list[str] = []
    for p in py_pins:
        if workflow_tag is not None:
            if p.ref not in (workflow_tag, workflow_sha):
                errors.append(
                    f"{p.file}:{p.line}: pyproject.toml pin {p.ref!r} disagrees with "
                    f"workflow pin {workflow_sha!r} ({workflow_tag!r})"
                )
            continue
        mapped_sha = tag_sha_map.get(p.ref) if tag_sha_map is not None else None
        if workflow_sha not in (p.ref, mapped_sha):
            errors.append(
                f"{p.file}:{p.line}: pyproject.toml pin {p.ref!r} disagrees with "
                f"workflow pin {workflow_sha!r}"
            )
    return errors


def check_overlay_pins(
    files: Mapping[str, str],
    *,
    tag_sha_map: Mapping[str, str] | None = None,
) -> PinCheckResult:
    """Verify every `e0da/tau` pin across workflows and `pyproject.toml` agrees."""
    pins = extract_overlay_pins(files)
    if not pins:
        return PinCheckResult(
            ok=False,
            pins=(),
            workflow_sha=None,
            workflow_tag=None,
            errors=("No e0da/tau pins found in overlay workflows or pyproject.toml.",),
        )

    wf_pins = [p for p in pins if p.kind == "workflow"]
    py_pins = [p for p in pins if p.kind == "pyproject"]

    workflow_sha, workflow_tag, errors = _check_workflow_pins(wf_pins)
    py_refs = {p.ref for p in py_pins}
    if len(py_refs) > 1:
        errors.append(f"pyproject.toml e0da/tau pins disagree: {', '.join(sorted(py_refs))}")
    if workflow_sha is not None:
        errors.extend(
            _check_pyproject_against_workflow(py_pins, workflow_sha, workflow_tag, tag_sha_map)
        )

    return PinCheckResult(
        ok=not errors,
        pins=pins,
        workflow_sha=workflow_sha,
        workflow_tag=workflow_tag,
        errors=tuple(errors),
    )


def _rewrite_workflow_text(text: str, *, sha: str, tag: str | None) -> str:
    suffix = f" # {tag}" if tag is not None else ""
    out_lines: list[str] = []
    for line in text.splitlines(keepends=True):
        ending = ""
        if line.endswith("\r\n"):
            body, ending = line[:-2], "\r\n"
        elif line.endswith("\n"):
            body, ending = line[:-1], "\n"
        else:
            body = line
        match = _WORKFLOW_USES_RE.match(body)
        if match is None:
            out_lines.append(line)
            continue
        new_body = f"{match.group('prefix')}{sha}{match.group('quote')}{suffix}"
        out_lines.append(f"{new_body}{ending}")
    return "".join(out_lines)


def _rewrite_pyproject_text(text: str, *, sha: str, tag: str | None) -> str:
    target = tag if tag is not None else sha
    raw_lines = text.splitlines(keepends=True)
    tau_sections = _tau_uv_sections([ln.rstrip("\r\n") for ln in raw_lines])
    current_section: str | None = None
    out_lines: list[str] = []
    for line in raw_lines:
        ending = ""
        if line.endswith("\r\n"):
            body, ending = line[:-2], "\r\n"
        elif line.endswith("\n"):
            body, ending = line[:-1], "\n"
        else:
            body = line

        sec = _TOML_SECTION_RE.match(body)
        if sec is not None:
            current_section = sec.group("name").strip()
            out_lines.append(line)
            continue

        updated = _PYPROJECT_GIT_URL_RE.sub(
            lambda m: f"{m.group('prefix')}{target}{m.group('suffix') or ''}",
            body,
        )
        inline = _UV_INLINE_RE.match(updated)
        if inline is not None:
            new_key = "rev" if tag is None else inline.group("key")
            updated = (
                f"{inline.group('before')}{new_key}{inline.group('eq')}"
                f"{inline.group('quote')}{target}{inline.group('quote')}{inline.group('after')}"
            )
        elif current_section in tau_sections:
            kv = _UV_KEY_RE.match(updated)
            if kv is not None:
                new_key = "rev" if tag is None else kv.group("key")
                updated = (
                    f"{kv.group('indent')}{new_key}{kv.group('eq')}"
                    f"{kv.group('quote')}{target}{kv.group('quote')}{kv.group('after')}"
                )
        out_lines.append(f"{updated}{ending}")
    return "".join(out_lines)


def rewrite_overlay_pins(
    files: Mapping[str, str],
    *,
    sha: str,
    tag: str | None = None,
) -> dict[str, str]:
    """Atomically rewrite all `e0da/tau` pins in workflows and `pyproject.toml`."""
    if not is_full_sha(sha):
        raise ValueError(f"Expected 40-char lowercase hex SHA, got {sha!r}")
    if tag is not None:
        parse_release_tag(tag)

    rewritten: dict[str, str] = {}
    for path, text in files.items():
        if _is_workflow_path(path):
            rewritten[path] = _rewrite_workflow_text(text, sha=sha, tag=tag)
        elif _is_pyproject_path(path):
            rewritten[path] = _rewrite_pyproject_text(text, sha=sha, tag=tag)
        else:
            rewritten[path] = text
    return rewritten
