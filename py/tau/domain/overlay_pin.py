"""Pure domain parser, consistency checker, and atomic rewriter for overlay e0da/tau pins."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, cast

from tau.domain.release import parse_release_tag

_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_WORKFLOW_USES_RE = re.compile(
    r"^(?P<prefix>\s*(?:-\s*)?uses:\s*['\"]?e0da/tau/(?P<path>[^@\s'\"]+)@)"
    r"(?P<ref>[^\s#'\"]+)(?P<quote>['\"]?)"
    r"(?P<trailing>[ \t]*#(?P<comment>.*))?[ \t]*$"
)
_WORKFLOW_USES_UNPINNED_RE = re.compile(
    r"^\s*(?:-\s*)?uses:\s*['\"]?e0da/tau(?:/[^@\s'\"]*)?['\"]?(?:\s+#.*)?\s*$"
)
_UV_LOCK_TAU_GIT_RE = re.compile(
    r"^(?:git\+)?https://github\.com/e0da/tau(?:\.git)?(?:\?[^#]*)?#(?P<sha>[0-9a-f]{40})$"
)
_UNPINNED_MISE_VERSIONS = frozenset({"latest", "*", "any"})
_PYPROJECT_GIT_URL_RE = re.compile(
    r"(?P<prefix>git\+https://github\.com/e0da/tau(?:\.git)?@)"
    r"(?P<ref>[^'\"\s#]+)"
    r"(?P<suffix>#[^'\"\s]*)?"
)
_PEP508_TAU_GIT_RE = re.compile(
    r"git\+https://github\.com/e0da/tau(?:\.git)?(?:@(?P<ref>[^'\"\s#]+))?(?:#[^'\"\s]*)?"
)
_TOML_SECTION_RE = re.compile(r"^\s*\[(?P<name>[^\]]+)\]\s*(?:#.*)?$")
_UV_INLINE_KEY_RE = re.compile(
    r"(?P<key>\b(?:rev|tag))(?P<eq>\s*=\s*)(?P<quote>['\"])(?P<ref>[^'\"]+)(?P=quote)"
)
_UV_KEY_RE = re.compile(
    r"^(?P<indent>\s*)(?P<key>rev|tag)(?P<eq>\s*=\s*)(?P<quote>['\"])(?P<ref>[^'\"]+)(?P=quote)(?P<after>.*)$"
)
_TAU_GIT_LINE_RE = re.compile(r"""git\s*=\s*['"]https://github\.com/e0da/tau(?:\.git)?['"]""")
_TAU_GIT_URLS = frozenset({"https://github.com/e0da/tau", "https://github.com/e0da/tau.git"})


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
    kind: Literal["workflow", "pyproject", "uv_lock"]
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


def _is_uv_lock_path(path: str) -> bool:
    normalized = path.replace("\\", "/")
    return normalized == "uv.lock" or normalized.endswith("/uv.lock")


def _is_mise_toml_path(path: str) -> bool:
    normalized = path.replace("\\", "/")
    return normalized == "mise.toml" or normalized.endswith("/mise.toml")


def _extract_comment_tag(comment: str | None) -> str | None:
    if comment is None:
        return None
    stripped = comment.strip()
    if not stripped:
        return None
    token = stripped.split()[0]
    try:
        parse_release_tag(token)
    except ValueError:
        return None
    return token


def _is_valid_pyproject_pin(ref: str) -> bool:
    if is_full_sha(ref):
        return True
    try:
        parse_release_tag(ref)
    except ValueError:
        return False
    return True


def _tau_uv_sections(lines: list[str]) -> set[str]:
    """Return `[tool.uv.sources...]` section names that declare git = e0da/tau(.git)."""
    current: str | None = None
    matched: set[str] = set()
    for line in lines:
        if line.lstrip().startswith("#"):
            continue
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
        if match is not None:
            pins.append(
                PinReference(
                    file=path,
                    line=lineno,
                    kind="workflow",
                    ref=match.group("ref"),
                    comment_tag=_extract_comment_tag(match.group("comment")),
                )
            )
        elif _WORKFLOW_USES_UNPINNED_RE.match(line):
            pins.append(PinReference(file=path, line=lineno, kind="workflow", ref="<unpinned>"))
    return pins


def _collect_pep508_pins(path: str, specs: object, pins: list[PinReference]) -> None:
    if not isinstance(specs, list):
        return
    for item in cast(list[object], specs):
        if not isinstance(item, str):
            continue
        for match in _PEP508_TAU_GIT_RE.finditer(item):
            ref = match.group("ref") or "<unpinned>"
            pins.append(PinReference(file=path, line=1, kind="pyproject", ref=ref))


def _collect_uv_source_pins(path: str, spec: object, pins: list[PinReference]) -> None:
    if isinstance(spec, list):
        for entry in cast(list[object], spec):
            _collect_uv_source_pins(path, entry, pins)
        return
    if not isinstance(spec, dict):
        return
    spec_map = cast(dict[str, object], spec)
    git_url = spec_map.get("git")
    if not isinstance(git_url, str) or git_url.rstrip("/") not in _TAU_GIT_URLS:
        return
    if "branch" in spec_map:
        pins.append(
            PinReference(
                file=path,
                line=1,
                kind="pyproject",
                ref=f"branch:{spec_map['branch']}",
            )
        )
    elif isinstance(spec_map.get("rev"), str):
        pins.append(PinReference(file=path, line=1, kind="pyproject", ref=str(spec_map["rev"])))
    elif isinstance(spec_map.get("tag"), str):
        pins.append(PinReference(file=path, line=1, kind="pyproject", ref=str(spec_map["tag"])))
    else:
        pins.append(PinReference(file=path, line=1, kind="pyproject", ref="<unpinned>"))


def _get_nested_dict(mapping: object, *keys: str) -> dict[str, object] | None:
    cur = mapping
    for key in keys:
        if not isinstance(cur, dict):
            return None
        cur = cast(dict[str, object], cur).get(key)
    return cast(dict[str, object], cur) if isinstance(cur, dict) else None


def _extract_pyproject_pins(path: str, text: str) -> list[PinReference]:
    data = cast(dict[str, object], tomllib.loads(text))
    pins: list[PinReference] = []

    project = _get_nested_dict(data, "project")
    if project is not None:
        _collect_pep508_pins(path, project.get("dependencies"), pins)

    opt_deps = _get_nested_dict(data, "project", "optional-dependencies")
    if opt_deps is not None:
        for group_specs in opt_deps.values():
            _collect_pep508_pins(path, group_specs, pins)

    dep_groups = _get_nested_dict(data, "dependency-groups")
    if dep_groups is not None:
        for group_specs in dep_groups.values():
            _collect_pep508_pins(path, group_specs, pins)

    sources = _get_nested_dict(data, "tool", "uv", "sources")
    if sources is not None:
        for spec in sources.values():
            _collect_uv_source_pins(path, spec, pins)

    return pins


def _extract_uv_lock_pins(path: str, text: str) -> tuple[list[PinReference], list[str]]:
    data = cast(dict[str, object], tomllib.loads(text))
    raw_packages = data.get("package")
    if not isinstance(raw_packages, list):
        return [], [f"{path}: missing [[package]] list"]

    pins: list[PinReference] = []
    errors: list[str] = []
    for item in cast(list[object], raw_packages):
        if not isinstance(item, dict):
            continue
        pkg = cast(dict[str, object], item)
        if pkg.get("name") != "tau":
            continue
        source = pkg.get("source")
        git_spec = cast(dict[str, object], source).get("git") if isinstance(source, dict) else None
        if not isinstance(git_spec, str):
            errors.append(f"{path}: package 'tau' is missing a source.git pin")
            continue
        match = _UV_LOCK_TAU_GIT_RE.fullmatch(git_spec)
        if match is None:
            errors.append(
                f"{path}: package 'tau' source.git {git_spec!r} must pin a "
                "40-char lowercase hex SHA"
            )
            continue
        pins.append(PinReference(file=path, line=1, kind="uv_lock", ref=match.group("sha")))
    return pins, errors


def _check_uv_lock_consistency(
    lock_files: list[str],
    lock_pins: list[PinReference],
    py_pins: list[PinReference],
    workflow_sha: str | None,
) -> list[str]:
    if not lock_files:
        return []
    if not lock_pins:
        return [f"{path}: no 'tau' package entry found" for path in lock_files]

    errors: list[str] = []
    lock_shas = {p.ref for p in lock_pins}
    if len(lock_shas) > 1:
        errors.append(f"uv.lock e0da/tau pins disagree: {', '.join(sorted(lock_shas))}")

    py_shas = sorted({p.ref for p in py_pins if is_full_sha(p.ref)})
    for lp in lock_pins:
        for py_sha in py_shas:
            if lp.ref != py_sha:
                errors.append(
                    f"{lp.file}:{lp.line}: uv.lock pin {lp.ref!r} disagrees with "
                    f"pyproject.toml pin {py_sha!r}"
                )
        if workflow_sha is not None and lp.ref != workflow_sha:
            errors.append(
                f"{lp.file}:{lp.line}: uv.lock pin {lp.ref!r} disagrees with "
                f"workflow pin {workflow_sha!r}"
            )
    return errors


def _extract_mise_uv_version(raw: object) -> str | None:
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, dict):
        ver = cast(dict[str, object], raw).get("version")
        return ver.strip() if isinstance(ver, str) else None
    return None


def _check_mise_toml(path: str, text: str) -> list[str]:
    data = cast(dict[str, object], tomllib.loads(text))
    tools = data.get("tools")
    if not isinstance(tools, dict):
        return [f"{path}: missing [tools] table declaring a pinned 'uv' version"]
    uv_pin = _extract_mise_uv_version(cast(dict[str, object], tools).get("uv"))
    if not uv_pin:
        return [f"{path}: [tools] must declare a pinned 'uv' version"]
    if uv_pin.lower() in _UNPINNED_MISE_VERSIONS:
        return [f"{path}: [tools].uv must be pinned to a concrete version, got {uv_pin!r}"]
    return []


def extract_overlay_pins(files: Mapping[str, str]) -> tuple[PinReference, ...]:
    """Extract all `e0da/tau` pin references from overlay workflow, pyproject, and uv.lock files."""
    pins: list[PinReference] = []
    for path in sorted(files):
        text = files[path]
        if _is_workflow_path(path):
            pins.extend(_extract_workflow_pins(path, text))
        elif _is_pyproject_path(path):
            pins.extend(_extract_pyproject_pins(path, text))
        elif _is_uv_lock_path(path):
            lock_pins, _ = _extract_uv_lock_pins(path, text)
            pins.extend(lock_pins)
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


def _check_pyproject_pins(py_pins: list[PinReference]) -> list[str]:
    errors: list[str] = []
    for p in py_pins:
        if not _is_valid_pyproject_pin(p.ref):
            errors.append(
                f"{p.file}:{p.line}: pyproject.toml pin {p.ref!r} must be a 40-char lowercase "
                "hex SHA or valid release tag (<cli>/vX.Y.Z)"
            )
    py_refs = {p.ref for p in py_pins}
    if len(py_refs) > 1:
        errors.append(f"pyproject.toml e0da/tau pins disagree: {', '.join(sorted(py_refs))}")
    return errors


def _collect_aux_checks(files: Mapping[str, str]) -> tuple[list[str], list[str], list[str]]:
    lock_files: list[str] = []
    lock_errors: list[str] = []
    mise_errors: list[str] = []
    for path in sorted(files):
        if _is_uv_lock_path(path):
            lock_files.append(path)
            _, errs = _extract_uv_lock_pins(path, files[path])
            lock_errors.extend(errs)
        elif _is_mise_toml_path(path):
            mise_errors.extend(_check_mise_toml(path, files[path]))
    return lock_files, lock_errors, mise_errors


def check_overlay_pins(
    files: Mapping[str, str],
    *,
    tag_sha_map: Mapping[str, str] | None = None,
) -> PinCheckResult:
    """Verify `e0da/tau` pins across workflows, `pyproject.toml`, `uv.lock`, and `mise.toml`."""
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
    lock_pins = [p for p in pins if p.kind == "uv_lock"]

    workflow_sha, workflow_tag, errors = _check_workflow_pins(wf_pins)
    errors.extend(_check_pyproject_pins(py_pins))
    if workflow_sha is not None:
        errors.extend(
            _check_pyproject_against_workflow(py_pins, workflow_sha, workflow_tag, tag_sha_map)
        )
    lock_files, lock_errors, mise_errors = _collect_aux_checks(files)
    errors.extend(lock_errors)
    errors.extend(mise_errors)
    if not lock_errors:
        errors.extend(_check_uv_lock_consistency(lock_files, lock_pins, py_pins, workflow_sha))

    return PinCheckResult(
        ok=not errors,
        pins=pins,
        workflow_sha=workflow_sha,
        workflow_tag=workflow_tag,
        errors=tuple(errors),
    )


def _split_line_ending(line: str) -> tuple[str, str]:
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n"):
        return line[:-1], "\n"
    return line, ""


def _rewrite_workflow_text(text: str, *, sha: str, tag: str | None) -> str:
    suffix = f" # {tag}" if tag is not None else ""
    out_lines: list[str] = []
    for line in text.splitlines(keepends=True):
        body, ending = _split_line_ending(line)
        match = _WORKFLOW_USES_RE.match(body)
        if match is None:
            out_lines.append(line)
            continue
        new_body = f"{match.group('prefix')}{sha}{match.group('quote')}{suffix}"
        out_lines.append(f"{new_body}{ending}")
    return "".join(out_lines)


def _rewrite_pyproject_line(
    body: str, *, target: str, tag: str | None, in_tau_section: bool
) -> str:
    updated = _PYPROJECT_GIT_URL_RE.sub(
        lambda m: f"{m.group('prefix')}{target}{m.group('suffix') or ''}",
        body,
    )
    if _TAU_GIT_LINE_RE.search(updated) and "{" in updated and "}" in updated:
        return _UV_INLINE_KEY_RE.sub(
            lambda m: (
                f"{'rev' if tag is None else m.group('key')}"
                f"{m.group('eq')}{m.group('quote')}{target}{m.group('quote')}"
            ),
            updated,
        )
    if in_tau_section:
        kv = _UV_KEY_RE.match(updated)
        if kv is not None:
            new_key = "rev" if tag is None else kv.group("key")
            return (
                f"{kv.group('indent')}{new_key}{kv.group('eq')}"
                f"{kv.group('quote')}{target}{kv.group('quote')}{kv.group('after')}"
            )
    return updated


def _rewrite_pyproject_text(text: str, *, sha: str, tag: str | None) -> str:
    target = tag if tag is not None else sha
    raw_lines = text.splitlines(keepends=True)
    tau_sections = _tau_uv_sections([ln.rstrip("\r\n") for ln in raw_lines])
    current_section: str | None = None
    out_lines: list[str] = []
    for line in raw_lines:
        body, ending = _split_line_ending(line)
        if body.lstrip().startswith("#"):
            out_lines.append(line)
            continue

        sec = _TOML_SECTION_RE.match(body)
        if sec is not None:
            current_section = sec.group("name").strip()
            out_lines.append(line)
            continue

        updated = _rewrite_pyproject_line(
            body,
            target=target,
            tag=tag,
            in_tau_section=current_section in tau_sections,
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
