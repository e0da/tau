"""Pure PR gate: GitHub's review decision, the latest run of each check at head, draft state."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Literal, cast

from tau.contracts.classification import LadderReport
from tau.contracts.pr import PullRequest, RequiredCheck, Review
from tau.contracts.system_model import (
    MergeMethod,
    PrincipalSpec,
    ReviewGroupSpec,
    ReviewPolicySpec,
    SystemModel,
)
from tau.domain.attack_lenses import AttackLensId, select_attack_lenses
from tau.domain.ladder import ladder_freshness_error
from tau.domain.pr_state import latest_runs
from tau.domain.release import parse_commit
from tau.domain.review_policy import (
    PrincipalReview,
    PrLifecycleStatus,
    PrReviewSnapshot,
    ReviewVerdict,
    evaluate_draft_to_ready,
    evaluate_ready_to_merge,
)
from tau.domain.verdict_record import VerdictRecord, parse_verdict_record, validate_verdict_record

PROTECTED_BASE = "main"
REVIEW_APP = "e0da-review[bot]"
REVIEW_CHECK_NAME = "tau / review"
POLICY_CHECK_NAME = "tau / policy"
DEFAULT_REVIEW_POLICY_ID = "review_policy.default_managed"
_APP_SELF_REFERENTIAL_CHECKS = frozenset({POLICY_CHECK_NAME, REVIEW_CHECK_NAME})
_WORKFLOW_SELF_REFERENTIAL_CHECKS = frozenset({"pr-ready-guard", "ci / pr-ready-guard"})
_REQUIRED_SELF_REFERENTIAL_CHECKS = frozenset(
    {"pr-ready-guard", "ci / pr-ready-guard", "pr-stack-membership", "ci / pr-stack-membership"}
)
VALID_AUTHORITY_MODES = frozenset({"three_principal", "review_quorum"})
DEFAULT_PR_BODY_PROFILE = "software_pr"
_MAX_PR_TITLE_SUMMARY_LENGTH = 72
VALID_PR_BODY_PROFILES = frozenset({"software_pr", "research_paper"})
VALID_REVIEW_EVENTS = frozenset({"APPROVE", "REQUEST_CHANGES", "COMMENT"})
_OK_CONCLUSIONS = frozenset({"SUCCESS", "NEUTRAL", "SKIPPED"})
REQUIRED_PR_SECTIONS = ("Verification", "Defenses", "Principles Cited")
_RESEARCH_CONCLUSION_HEADINGS = frozenset({"discussion and conclusion", "discussion", "conclusion"})
_DISALLOWED_MATH_MACROS = (r"\operatorname",)
_DISALLOWED_MATH_MACRO_RE = re.compile(
    r"(?:" + "|".join(re.escape(macro) for macro in _DISALLOWED_MATH_MACROS) + r")\b"
)
_BACKTICK_MATH_RE = re.compile(r"(?<![\\$])\$`([^`\n]+?)`\$(?!\$)")
_MATH_BLOCK_RE = re.compile(
    r"(?<!\\)\$\$(.+?)(?<!\\)\$\$|(?<![\\$])\$(?![\s$])([^\n$]*?(?<![\s\\$]))\$(?![\d$])",
    re.DOTALL,
)
_TLDR_LEAD_RE = re.compile(r"^\*\*TL;DR:?\*\*:?\s*(.*)$")
_ABSTRACT_LEAD_RE = re.compile(r"^\*\*Abstract:?\*\*:?\s*(.*)$")
_SUBHEADING_RE = re.compile(r"^(#{2,3})\s+(.+?)\s*$")
_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_MAX_FENCE_INDENT = 3
_GITHUB_BLOB_PATH_RE = re.compile(
    r"https?://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/blob/"
    r"[A-Za-z0-9_.-]+/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.[A-Za-z0-9_+-]+"
    r"(?:#L\d+(?:-L?\d+)?)?",
    re.IGNORECASE,
)
_USER_STORY_RE = re.compile(
    r"^As an? \*\*(?P<role>[^*\n]+?)\*\*, I can \*\*(?P<capability>[^*\n]+?)\*\*, "
    r"so that \*\*(?P<outcome>[^*\n]+?)\*\*\.$"
)
_HEADING_RE = re.compile(r"^##\s+(.+?)\s*$")
_BULLET_LINE_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(.*)$")
_ISSUE_REF_RE = re.compile(r"(?<![A-Za-z0-9_/#&])(?:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)?#\d+\b")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_FENCED_CODE_RE = re.compile(r"(```|~~~).*?\1", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"(`+)(?!`)([^\n]+?)(?<!`)\1(?!`)")
_UI_EXTENSIONS = (".heex", ".html", ".css", ".scss", ".tsx", ".jsx", ".vue", ".svelte")
_UI_SUFFIXES = ("_live.ex", "_html.ex", "_components.ex")
_VISUAL_EVIDENCE_PATTERNS = (
    re.compile(r"!\[[^\]]*\]\([^)\s]+[^)]*\)"),
    re.compile(r"<img\b[^>]*>", re.IGNORECASE),
    re.compile(r"<video\b[^>]*>", re.IGNORECASE),
    re.compile(r"https://github\.com/user-attachments/assets/[^\s)\"'>]+", re.IGNORECASE),
)

FLAKE_FIX_PROOF_TEMPLATE = (
    "Deterministic flake-fix proof: (1) classify the race, (2) name the causal code path, "
    "(3) force the interleaving with a deterministic red -> green test, and (4) run once."
)
_BLOCKQUOTE_LINE_RE = re.compile(r"^\s*>")
_GFM_REF_NEGATION_RE = re.compile(
    r"\b(?:"
    r"(?:forbid\w*|prohibit\w*|ban\w*|reject\w*|flag\w*|lint\w*|detect\w*|disallow\w*)\s+"
    r"(?:(?:bare\s+)?backtick\w*|inline[- ]code|"
    r"(?:redundant\s+)?manual\s+(?:markdown\s+)?(?:issue|pr|github)\s+link\w*)|"
    r"(?:do\s+not|don'?t|never)\s+(?:backtick|"
    r"wrap\s+(?:issue|pr|gfm)\s+(?:ref\w*|number\w*)|"
    r"use\s+manual\s+(?:markdown\s+)?(?:issue|pr|github)\s+link\w*)|"
    r"instead\s+of\s+(?:backtick\w*|inline[- ]code|"
    r"(?:redundant\s+)?manual\s+(?:markdown\s+)?(?:issue|pr|github)\s+link\w*)|"
    r"break\w*\s+github\s+autolink\w*|"
    r"enforce\w*\s+(?:plain\s+)?bare\s+gfm"
    r")\b",
    re.IGNORECASE,
)
_BACKTICKED_GFM_REF_INNER_RE = re.compile(r"^(?:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#\d+|#\d{1,5})$")
_MANUAL_GFM_LINK_RE = re.compile(
    r"\[(?:`?(?:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)?#\d+`?)\]"
    r"\(https?://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/(?:issues|pull)/\d+/?\)",
    re.IGNORECASE,
)
_REPEAT_RUN_NEGATION_RE = re.compile(
    r"\b(?:"
    r"(?:forbid\w*|prohibit\w*|ban\w*|reject\w*|flag\w*|lint\w*|detect\w*)\s+"
    r"(?:repeat-run|probabilistic\s+repeat|count\s+evidence|claims?\s+like)|"
    r"(?:do\s+not|don'?t|never)\s+cite\b|"
    r"instead\s+of\s+(?:repeat-run|\d+/\d+|\d+x|x\d+|citing)|"
    r"anti-pattern|"
    r"not\s+valid\s+(?:flake-fix\s+)?proof|"
    r"repeat-run\s+(?:count\s+)?evidence\s+(?:is\s+)?not|"
    r"without\s+relying\s+on\s+repeat-run"
    r")\b",
    re.IGNORECASE,
)
_REPEAT_RUN_EVIDENCE_PATTERNS = (
    re.compile(r"--repeat-each(?:=\d+|\s+\d+)?\b", re.IGNORECASE),
    re.compile(
        r"\b(?:pytest|go\s+test|playwright|cargo\s+test|vitest|jest|mix\s+test)"
        r"\b[^\n]*?(?:--count|-count)(?:=\d+|\s+\d+)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:passed|green|succeeded|clean|ok)\s+\d+/\d+\s+"
        r"(?:consecutive\s+)?(?:times|runs?|iterations?|repeats?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b\d+/\d+\s+(?:consecutive\s+)?(?:runs?|times|iterations?|repeats?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b\d+x\s+(?:repeat\w*|runs?|in\s+a\s+row|consecutive|passed|green|clean|"
        r"without\s+(?:fail\w*|flak\w*))\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:ran|run|executed|repeated|passed|tested)\s+"
        r"(?:it\s+|the\s+test(?:\s+suite)?\s+)?\d+x\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bx\d+\s+(?:runs?|repeats?|passed|green|clean|in\s+a\s+row|consecutive|"
        r"without\s+(?:fail\w*|flak\w*))\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:ran|run|passed|repeated|tested)\s+x\d+\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:ran|run|executed|repeated|passed|looped)\s+"
        r"(?:it\s+|the\s+test(?:\s+suite)?\s+)?\d+\s+"
        r"(?:consecutive\s+)?(?:times|runs?|iterations?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b\d+\s+consecutive\s+(?:green\s+)?(?:passes|runs?|iterations?|times)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b\d+\s+(?:consecutive\s+)?(?:runs?|iterations?)\s+"
        r"(?:green|passed|clean|without\s+(?:fail\w*|flak\w*)|in\s+a\s+row)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:all|consecutive)\s+runs?\s+green\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:stress|soak|repeat)\s+loop\s+"
        r"(?:passed|green|clean|succeeded|without\s+(?:fail\w*|flak\w*))\b",
        re.IGNORECASE,
    ),
)


_SHA_RE = re.compile(r"\b([0-9a-f]{7,40})\b", re.IGNORECASE)
_URL_RE = re.compile(r"https?://\S+|file://\S+", re.IGNORECASE)
_BACKTICK_PATH_RE = re.compile(r"`([^`\s]+)`")
_PLAIN_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_./:-])((?:\.?[A-Za-z0-9_-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z0-9_+-]+)(?::\d+(?:-\d+)?)?(?:#L\d+(?:-L?\d+)?)?"
)


def _normalize_repo_path(raw: str) -> str:
    cleaned = raw.strip().strip("`'\"").replace("\\", "/")
    cleaned = re.sub(r"(?:#L\d+(?:-L?\d+)?|:\d+(?:-\d+)?)$", "", cleaned)
    if cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def _looks_like_repo_path(candidate: str) -> bool:
    if not candidate or "/" not in candidate:
        return False
    if candidate.startswith(("/", "http://", "https://", "file://")):
        return False
    last = candidate.rsplit("/", 1)[-1]
    return "." in last and not last.startswith(".")


def _extract_cited_paths(claim_text: str) -> tuple[str, ...]:
    scrubbed = _URL_RE.sub(" ", claim_text)
    found: list[str] = []
    seen: set[str] = set()
    for match in _BACKTICK_PATH_RE.finditer(scrubbed):
        norm = _normalize_repo_path(match.group(1))
        if _looks_like_repo_path(norm) and norm not in seen:
            seen.add(norm)
            found.append(norm)
    without_backticks = _BACKTICK_PATH_RE.sub(" ", scrubbed)
    for match in _PLAIN_PATH_RE.finditer(without_backticks):
        norm = _normalize_repo_path(match.group(1))
        if _looks_like_repo_path(norm) and norm not in seen:
            seen.add(norm)
            found.append(norm)
    return tuple(found)


_MIN_SHA_LEN = 7


def verify_fix_claim(
    claim_text: str,
    *,
    commit_sha: str,
    changed_files: Sequence[str],
) -> list[str]:
    """Validate that a fixup claim cites `commit_sha` and only modified files (#652)."""
    target_sha = commit_sha.strip().lower()
    if len(target_sha) < _MIN_SHA_LEN or not re.fullmatch(r"[0-9a-f]{7,40}", target_sha):
        return [f"Invalid commit SHA {commit_sha!r}; expected 7-40 hex characters."]

    errors: list[str] = []
    cited_shas = [m.group(1).lower() for m in _SHA_RE.finditer(claim_text)]
    if not any(target_sha.startswith(sha) or sha.startswith(target_sha) for sha in cited_shas):
        errors.append(
            f"Fix claim does not cite commit {target_sha[:12]} "
            "(expected a 7-40 char hex SHA matching the commit)."
        )

    modified = {_normalize_repo_path(p) for p in changed_files if p.strip()}
    cited_paths = _extract_cited_paths(claim_text)
    matched = [p for p in cited_paths if p in modified]
    unmodified = [p for p in cited_paths if p not in modified]

    if not matched:
        errors.append(f"Fix claim does not cite any file modified in commit {target_sha[:12]}.")
    for path in unmodified:
        errors.append(
            f"Fix claim cites file {path!r} which was not modified in commit {target_sha[:12]}."
        )
    return errors


def is_ui_file(path: str) -> bool:
    """Return True when a repository path belongs to a rendered UI surface (#577)."""
    normalized = path.strip().replace("\\", "/").lower()
    if not normalized:
        return False
    if normalized.endswith(_UI_EXTENSIONS) or normalized.endswith(_UI_SUFFIXES):
        return True
    return (
        normalized.startswith(("assets/js/", "assets/css/"))
        or "/assets/js/" in normalized
        or "/assets/css/" in normalized
    )


def body_has_visual_evidence(body: str) -> bool:
    """Return True when a PR body includes inline screenshot, GIF, or video evidence (#577)."""
    cleaned = _HTML_COMMENT_RE.sub("", body)
    cleaned = _FENCED_CODE_RE.sub("", cleaned)
    cleaned = _INLINE_CODE_RE.sub("", cleaned)
    return any(pattern.search(cleaned) is not None for pattern in _VISUAL_EVIDENCE_PATTERNS)


_PLACEHOLDER_ONLY_RE = re.compile(r"^(?:[-*]\s*)?(?:\.\.\.|tbd|todo|n/?a|<[^>]+>)\.?$", re.I)
_LABELLED_BULLET_RE = re.compile(
    r"^(?P<indent>\s*)[-*]\s+\*\*(?P<label>[^*]+?)\*\*\s*(?P<rest>.*)$"
)
_SOLE_NONE_DEFENSE_RE = re.compile(
    r"^(?:[-*]\s*)?(?:defense:\s*)?(?:none\s+added|no\s+defenses?\s+added|none)\.?$",
    re.I,
)
_ANY_NONE_DEFENSE_RE = re.compile(r"\b(?:none\s+added|no\s+defenses?\s+added)\b", re.I)
_WHICH_REPO_LABEL_RE = re.compile(r"^which\s+repo\??$", re.I)
_RED_LABEL_RE = re.compile(r"(?:observed\s+failure|\bred\b|legacy\s+pin)", re.I)
_GREEN_LABEL_RE = re.compile(r"(?:passing\s+checks?|\bgreen\b)", re.I)


def _clean_section_text(lines: list[str]) -> str:
    return _HTML_COMMENT_RE.sub("", "\n".join(lines)).strip()


def _is_meaningful_line(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped and stripped != "-" and _PLACEHOLDER_ONLY_RE.fullmatch(stripped) is None)


def _section_has_content(lines: list[str]) -> bool:
    return any(_is_meaningful_line(line) for line in _clean_section_text(lines).splitlines())


def _extract_labelled_fields(lines: list[str]) -> list[tuple[str, str]]:
    """Extract `(label, content)` for labelled bullets, including indented child lines."""
    raw_lines = _clean_section_text(lines).splitlines()
    fields: list[tuple[str, str]] = []
    idx = 0
    while idx < len(raw_lines):
        match = _LABELLED_BULLET_RE.match(raw_lines[idx])
        if match is None:
            idx += 1
            continue
        base_indent = len(match.group("indent"))
        label = match.group("label").strip().rstrip(":?")
        rest = match.group("rest").strip().lstrip(":").strip()
        parts: list[str] = [rest] if rest else []
        idx += 1
        while idx < len(raw_lines):
            nxt = raw_lines[idx]
            if not nxt.strip():
                idx += 1
                continue
            nxt_indent = len(nxt) - len(nxt.lstrip())
            if nxt_indent <= base_indent:
                break
            parts.append(nxt.strip())
            idx += 1
        fields.append((label, "\n".join(parts).strip()))
    return fields


def _blank_labelled_field_errors(section: str, lines: list[str]) -> list[str]:
    errors: list[str] = []
    for label, content in _extract_labelled_fields(lines):
        if not any(_is_meaningful_line(line) for line in content.splitlines()):
            errors.append(
                f"PR body section '## {section}' leaves template field '**{label}**' blank "
                "or untouched; fill it in or add indented evidence beneath it."
            )
    return errors


def _group_top_level_bullets(lines: list[str]) -> list[str]:
    raw_lines = [line for line in _clean_section_text(lines).splitlines() if line.strip()]
    if not raw_lines:
        return []
    bullet_indents = [
        len(line) - len(line.lstrip())
        for line in raw_lines
        if line.lstrip().startswith(("- ", "* "))
    ]
    if not bullet_indents:
        return ["\n".join(raw_lines)]
    top_indent = min(bullet_indents)
    entries: list[list[str]] = []
    for line in raw_lines:
        indent = len(line) - len(line.lstrip())
        if indent == top_indent and line.lstrip().startswith(("- ", "* ")):
            entries.append([line])
        elif entries:
            entries[-1].append(line)
        else:
            entries.append([line])
    return ["\n".join(group).strip() for group in entries]


def _has_defense_location(entry: str) -> bool:
    return bool(_extract_cited_paths(entry) or _GITHUB_BLOB_PATH_RE.search(entry))


def _defenses_section_errors(lines: list[str]) -> list[str]:
    entries = _group_top_level_bullets(lines)
    if not entries:
        return []
    if len(entries) == 1 and _SOLE_NONE_DEFENSE_RE.fullmatch(entries[0].strip()) is not None:
        return []
    errors: list[str] = []
    for idx, entry in enumerate(entries, start=1):
        if _SOLE_NONE_DEFENSE_RE.fullmatch(entry.strip()) is not None or (
            _ANY_NONE_DEFENSE_RE.search(entry) is not None and not _has_defense_location(entry)
        ):
            errors.append(
                "PR body section '## Defenses' mixes 'none added' with other entries; "
                "'none added' must be the sole declaration (#527)."
            )
            continue
        if not _has_defense_location(entry):
            errors.append(
                f"PR body section '## Defenses' entry #{idx} must name a repository "
                "`path:line` or `path/to/file` location and the requirement it serves (#527)."
            )
    return errors


def _verification_structure_errors(lines: list[str], *, tier: str) -> list[str]:
    fields = _extract_labelled_fields(lines)
    populated = [
        label
        for label, content in fields
        if any(_is_meaningful_line(line) for line in content.splitlines())
    ]
    errors: list[str] = []
    if not any(_WHICH_REPO_LABEL_RE.fullmatch(label) for label in populated):
        errors.append(
            "PR body section '## Verification' is missing the required '**Which repo?**' "
            "public/overlay boundary declaration (#527)."
        )
    if not any(_GREEN_LABEL_RE.search(label) for label in populated):
        errors.append(
            "PR body section '## Verification' must include a populated "
            "'**Passing checks (Green):**' field (#527)."
        )
    if tier == "tier_2" and not any(_RED_LABEL_RE.search(label) for label in populated):
        errors.append(
            "Tier-2 PR '## Verification' must include a populated "
            "'**Observed failure (Red) / Legacy pin:**' field (#527)."
        )
    return errors


def _tier_applicable_body_errors(
    sections: dict[str, list[str]],
    *,
    changed_files: Sequence[str],
) -> list[str]:
    if not changed_files:
        return []
    selection = select_attack_lenses(changed_files)
    if selection.tier == "tier_0":
        return []

    errors: list[str] = []
    if "Summary" not in sections or not _section_has_content(sections["Summary"]):
        errors.append(
            "PR body section '## Summary' is required for code changes and must not be empty "
            "or placeholder-only (#527)."
        )
    if "Verification" in sections and _section_has_content(sections["Verification"]):
        errors.extend(_verification_structure_errors(sections["Verification"], tier=selection.tier))
    if "Defenses" in sections and _section_has_content(sections["Defenses"]):
        errors.extend(_defenses_section_errors(sections["Defenses"]))
    return errors


def _update_fence_state(line: str, fence: tuple[str, int] | None) -> tuple[str, int] | None:
    if fence is None:
        match = _FENCE_OPEN_RE.match(line)
        if match is not None:
            marker, info = match.group(1), match.group(2)
            if marker[0] == "~" or "`" not in info:
                return (marker[0], len(marker))
        return None
    char, length = fence
    stripped = line.lstrip(" ")
    leading_spaces = len(line) - len(stripped)
    closing = stripped.rstrip(" \t")
    if leading_spaces <= _MAX_FENCE_INDENT and len(closing) >= length and set(closing) == {char}:
        return None
    return fence


def _scan_markdown_lines(lines: Sequence[str]) -> list[tuple[str, bool]]:
    uncommented = _HTML_COMMENT_RE.sub("", "\n".join(lines)).splitlines()
    scanned: list[tuple[str, bool]] = []
    fence: tuple[str, int] | None = None
    for line in uncommented:
        if fence is not None:
            scanned.append((line, True))
            fence = _update_fence_state(line, fence)
            continue
        opened = _update_fence_state(line, None)
        if opened is not None:
            fence = opened
            scanned.append((line, True))
        else:
            scanned.append((line, False))
    return scanned


def _parse_sections(lines: list[str]) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line, in_fence in _scan_markdown_lines(lines):
        heading = None if in_fence else _HEADING_RE.match(line)
        if heading is not None:
            title = heading.group(1)
            current = title
            sections.setdefault(title, [])
        elif current is not None:
            sections[current].append(line)
    return sections


def _body_profile_error(body_profile: str) -> str | None:
    if body_profile in VALID_PR_BODY_PROFILES:
        return None
    return (
        f"Unsupported pr.body_profile {body_profile!r}; "
        f"expected one of {sorted(VALID_PR_BODY_PROFILES)}."
    )


def _preamble_paragraphs(lines: list[str]) -> list[list[str]]:
    preamble_lines: list[str] = []
    for line, in_fence in _scan_markdown_lines(lines):
        if not in_fence and _HEADING_RE.match(line) is not None:
            break
        preamble_lines.append(line)
    blocks = re.split(r"\n\s*\n", "\n".join(preamble_lines).strip())
    return [[ln.strip() for ln in b.splitlines() if ln.strip()] for b in blocks if b.strip()]


def _has_lead(paragraph: list[str], pattern: re.Pattern[str]) -> bool:
    match = pattern.match(paragraph[0])
    return match is not None and any(
        _is_meaningful_line(p) for p in (match.group(1), *paragraph[1:])
    )


def _find_defenses_lines(lines: list[str]) -> list[str] | None:
    level: int | None = None
    collected: list[str] = []
    for line, in_fence in _scan_markdown_lines(lines):
        if not in_fence and (match := _SUBHEADING_RE.match(line)) is not None:
            cur_level, title = len(match.group(1)), match.group(2).strip().lower()
            if level is not None and cur_level <= level:
                break
            if level is None and title == "defenses":
                level = cur_level
                continue
        if level is not None:
            collected.append(line)
    return collected if level is not None else None


def _reproduce_own_lines(lines: Sequence[str]) -> list[str]:
    own: list[str] = []
    in_defenses = False
    for line, in_fence in _scan_markdown_lines(lines):
        if not in_fence and (match := _SUBHEADING_RE.match(line)) is not None:
            in_defenses = match.group(2).strip().lower() == "defenses"
            continue
        if not in_defenses:
            own.append(line)
    return own


def _research_defenses_errors(lines: list[str]) -> list[str]:
    defenses = _find_defenses_lines(lines)
    if defenses is None:
        return ["Research paper PR body is missing '## Defenses' or '### Defenses'."]
    if not _section_has_content(defenses):
        return ["Research paper PR body 'Defenses' section must not be empty."]
    return _blank_labelled_field_errors("Defenses", defenses) + _defenses_section_errors(defenses)


def _extract_prose_math(prose_lines: list[str]) -> list[str]:
    if not prose_lines:
        return []
    prose = "\n".join(prose_lines)
    backtick_math = [match.group(1) for match in _BACKTICK_MATH_RE.finditer(prose)]
    cleaned = _INLINE_CODE_RE.sub("", _BACKTICK_MATH_RE.sub(" ", prose))
    delimited_math = [
        segment
        for match in _MATH_BLOCK_RE.finditer(cleaned)
        if (segment := match.group(1) if match.group(1) is not None else match.group(2))
    ]
    return backtick_math + delimited_math


def _extract_math_segments(lines: Sequence[str]) -> list[str]:
    uncommented = _HTML_COMMENT_RE.sub("", "\n".join(lines)).splitlines()
    segments: list[str] = []
    prose_buf: list[str] = []
    fence: tuple[str, int] | None = None
    in_math_fence = False
    for line in uncommented:
        if fence is not None:
            next_fence = _update_fence_state(line, fence)
            if next_fence is None:
                fence = None
                in_math_fence = False
            elif in_math_fence:
                segments.append(line)
            continue
        opened = _update_fence_state(line, None)
        if opened is not None:
            segments.extend(_extract_prose_math(prose_buf))
            prose_buf.clear()
            fence = opened
            info = line.lstrip(" ").lstrip(opened[0]).strip().split()
            in_math_fence = bool(info) and info[0].lower() == "math"
        else:
            prose_buf.append(line)
    segments.extend(_extract_prose_math(prose_buf))
    return segments


def _disallowed_math_macro_errors(lines: Sequence[str]) -> list[str]:
    found = _dedupe_ci(
        [
            match.group(0)
            for segment in _extract_math_segments(lines)
            for match in _DISALLOWED_MATH_MACRO_RE.finditer(segment)
        ]
    )
    if not found:
        return []
    cited = ", ".join(f"`{macro}`" for macro in found)
    return [
        "Research paper PR body uses disallowed GitHub-Markdown LaTeX macro(s) in math "
        f"({cited}); use plain prose or supported standard math notation "
        r"(e.g., `\mathrm{...}`) instead."
    ]


def _research_paper_body_errors(lines: list[str], sections: dict[str, list[str]]) -> list[str]:
    errors: list[str] = []
    paragraphs = _preamble_paragraphs(lines)
    if not paragraphs or not _has_lead(paragraphs[0], _TLDR_LEAD_RE):
        errors.append("Research paper PR body must open with a substantive '**TL;DR**' paragraph.")
    if not any(_has_lead(p, _ABSTRACT_LEAD_RE) for p in paragraphs):
        errors.append("Research paper PR body must include a substantive '**Abstract**' paragraph.")
    conclusions = [
        s for h, s in sections.items() if h.strip().lower() in _RESEARCH_CONCLUSION_HEADINGS
    ]
    if not conclusions:
        errors.append(
            "Research paper PR body is missing a conclusion section "
            "('## Discussion and conclusion', '## Discussion', or '## Conclusion')."
        )
    elif not any(_section_has_content(sec) for sec in conclusions):
        errors.append("Research paper PR body conclusion section must not be empty.")
    reproduce = [sec for h, sec in sections.items() if h.strip().lower() == "reproduce"]
    if not reproduce:
        errors.append("Research paper PR body is missing required section '## Reproduce'.")
    elif not any(_section_has_content(_reproduce_own_lines(sec)) for sec in reproduce):
        errors.append("Research paper PR body section '## Reproduce' must not be empty.")
    return errors + _research_defenses_errors(lines) + _disallowed_math_macro_errors(lines)


def optional_system_model_checkout_error(
    *,
    local_repo_slug: str | None,
    target_repo: str | None,
    detail: str,
    tracked_model_ref: str | None = None,
) -> str | None:
    """Return an error when a missing system model cannot be omitted for target_repo."""
    cleaned_local = (local_repo_slug or "").strip()
    cleaned_target = (target_repo or "").strip()
    cleaned_tracked = (tracked_model_ref or "").strip()
    if not cleaned_local:
        target_label = cleaned_target or "<current checkout>"
        return (
            f"cannot omit schemas/system_model.cue for target repo {target_label!r}: "
            f"current directory is not inside a git worktree with a GitHub origin remote ({detail})"
        )
    if cleaned_target and cleaned_local.casefold() != cleaned_target.casefold():
        return (
            f"cannot omit schemas/system_model.cue for target repo {cleaned_target!r}: "
            f"local checkout origin is {cleaned_local!r} ({detail})"
        )
    if cleaned_tracked:
        target_label = cleaned_target or cleaned_local
        return (
            f"cannot omit schemas/system_model.cue for target repo {target_label!r}: "
            f"schemas/system_model.cue is tracked in {cleaned_tracked} but missing on disk "
            f"({detail})"
        )
    return None


def pr_body_errors(
    body: str,
    *,
    changed_files: Sequence[str] = (),
    body_profile: str = DEFAULT_PR_BODY_PROFILE,
) -> list[str]:
    """Validate a PR body against `pr.body_profile` and universal PR hygiene rules."""
    if (profile_err := _body_profile_error(body_profile)) is not None:
        return [profile_err]
    lines = body.replace("\r\n", "\n").splitlines()
    sections = _parse_sections(lines)
    profile_errors = (
        _research_paper_body_errors(lines, sections)
        if body_profile == "research_paper"
        else _software_pr_body_errors(lines, sections, changed_files=changed_files)
    )
    return profile_errors + _universal_pr_body_errors(body, changed_files=changed_files)


def evaluate_review_packet(
    pr: PullRequest, *, body_profile: str = DEFAULT_PR_BODY_PROFILE
) -> list[str]:
    """Check the reviewable publication inputs without consulting merge evidence."""
    if pr.state != "OPEN" or re.fullmatch(r"[0-9a-fA-F]{40}", pr.head_ref_oid) is None:
        return ["Review packet must identify an open PR and its full 40-hex current head SHA."]

    paths = tuple(
        path for entry in pr.files if isinstance(path := entry.get("path"), str) and path.strip()
    )
    if pr.changed_file_count != len(paths) or len(set(paths)) != len(pr.files):
        return ["Review packet has missing or incomplete changed-file scope."]

    title = pr.title.strip()
    errors: list[str] = []
    if not title or len(title.splitlines()) != 1:
        errors.append("Review packet requires a non-empty single-line title.")
    elif body_profile == DEFAULT_PR_BODY_PROFILE:
        summary = title.partition(":")[2]
        if (
            parse_commit(title) is None
            or not summary.startswith(" ")
            or not 0 < len(summary[1:]) <= _MAX_PR_TITLE_SUMMARY_LENGTH
        ):
            errors.append(
                "PR title must follow Conventional Commits with a 1-72 character summary."
            )
    errors.extend(pr_body_errors(pr.body, changed_files=paths, body_profile=body_profile))
    return errors


def _software_pr_body_errors(
    lines: list[str], sections: dict[str, list[str]], *, changed_files: Sequence[str]
) -> list[str]:
    first_line = next((line.strip() for line in lines if line.strip()), "")
    errors: list[str] = []
    match = _USER_STORY_RE.fullmatch(first_line)
    if match is None or any(
        not slot.strip() or slot.strip() == "..."
        for slot in (match.group("role"), match.group("capability"), match.group("outcome"))
    ):
        errors.append(
            "PR body must open with 'As a/an **...**, I can **...**, so that **...**.' "
            "(plain sentence-case boilerplate, bold slot contents, no 'I want')."
        )
    if "Summary" in sections:
        if not _section_has_content(sections["Summary"]):
            errors.append("PR body section '## Summary' must not be empty.")
        else:
            errors.extend(_blank_labelled_field_errors("Summary", sections["Summary"]))
    for section in REQUIRED_PR_SECTIONS:
        if section not in sections:
            errors.append(f"PR body is missing required section '## {section}'.")
        elif not _section_has_content(sections[section]):
            errors.append(f"PR body section '## {section}' must not be empty.")
        else:
            errors.extend(_blank_labelled_field_errors(section, sections[section]))
    errors.extend(_tier_applicable_body_errors(sections, changed_files=changed_files))
    return errors


def _universal_pr_body_errors(body: str, *, changed_files: Sequence[str]) -> list[str]:
    errors: list[str] = []
    if any(is_ui_file(path) for path in changed_files) and not body_has_visual_evidence(body):
        errors.append(
            "PR touches UI surface files but body lacks inline visual evidence "
            "(screenshot, GIF, or video; see #577)."
        )
    errors.extend(repeat_run_evidence_errors(body))
    errors.extend(related_section_errors(body))
    errors.extend(gfm_reference_errors(body))
    return errors


def related_section_errors(text: str) -> tuple[str, ...]:
    """Flag comma-packed issue references in `## Related` bullet lists (#741)."""
    cleaned = _FENCED_CODE_RE.sub("", _HTML_COMMENT_RE.sub("", text.replace("\r\n", "\n")))
    sections = _parse_sections(cleaned.splitlines())
    errors: list[str] = []
    for heading, section_lines in sections.items():
        if heading.strip().lower() != "related":
            continue
        for raw_line in section_lines:
            bullet = _BULLET_LINE_RE.match(raw_line)
            if bullet is None:
                continue
            refs = _ISSUE_REF_RE.findall(_URL_RE.sub("", bullet.group(1)))
            if len(refs) > 1:
                cited = ", ".join(refs)
                errors.append(
                    f"## Related bullet packs multiple issue references ({cited}); "
                    "put one bare `#N` per bullet (ISO 24495-1)."
                )
    return tuple(errors)


def _line_repeat_run_matches(line: str) -> list[str]:
    if _BLOCKQUOTE_LINE_RE.match(line) or _REPEAT_RUN_NEGATION_RE.search(line) is not None:
        return []
    return [
        " ".join(match.group(0).split())
        for pattern in _REPEAT_RUN_EVIDENCE_PATTERNS
        for match in pattern.finditer(line)
    ]


def repeat_run_evidence_errors(text: str) -> list[str]:
    """Flag repeat-run count evidence claims in PR bodies and flake records (#721)."""
    cleaned = _FENCED_CODE_RE.sub("", _HTML_COMMENT_RE.sub("", text.replace("\r\n", "\n")))
    matches: list[str] = []
    seen: set[str] = set()
    for raw_line in cleaned.splitlines():
        for snippet in _line_repeat_run_matches(raw_line):
            key = snippet.lower()
            if key not in seen:
                seen.add(key)
                matches.append(snippet)
    if not matches:
        return []
    cited = ", ".join(repr(item) for item in matches[:5])
    return [
        f"Repeat-run count evidence is not valid flake-fix proof ({cited}). "
        f"Probabilistic passes do not prove a race is fixed. {FLAKE_FIX_PROOF_TEMPLATE}"
    ]


def _dedupe_ci(items: Sequence[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        key = item.lower()
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def _line_gfm_ref_violations(line: str) -> tuple[list[str], list[str]]:
    if _BLOCKQUOTE_LINE_RE.match(line) or _GFM_REF_NEGATION_RE.search(line) is not None:
        return [], []
    manual = [match.group(0) for match in _MANUAL_GFM_LINK_RE.finditer(line)]
    without_manual = _MANUAL_GFM_LINK_RE.sub(" ", line)
    backticked = [
        match.group(0)
        for match in _INLINE_CODE_RE.finditer(without_manual)
        if _BACKTICKED_GFM_REF_INNER_RE.fullmatch(match.group(2).strip().strip("`").strip())
        is not None
    ]
    return backticked, manual


def gfm_reference_errors(text: str) -> tuple[str, ...]:
    """Enforce bare GFM issue/PR references (#123 or owner/repo#123) in prose (#740)."""
    cleaned = _FENCED_CODE_RE.sub("", _HTML_COMMENT_RE.sub("", text.replace("\r\n", "\n")))
    backticked_raw: list[str] = []
    manual_raw: list[str] = []
    for raw_line in cleaned.splitlines():
        line_backticked, line_manual = _line_gfm_ref_violations(raw_line)
        backticked_raw.extend(line_backticked)
        manual_raw.extend(line_manual)

    backticked = _dedupe_ci(backticked_raw)
    manual_links = _dedupe_ci(manual_raw)
    errors: list[str] = []
    if backticked:
        cited = ", ".join(repr(item) for item in backticked[:5])
        errors.append(
            f"Backticked issue/PR references break GitHub autolinking ({cited}). "
            "Use plain bare GFM references (#123 or owner/repo#123) instead."
        )
    if manual_links:
        cited = ", ".join(repr(item) for item in manual_links[:5])
        errors.append(
            f"Redundant manual Markdown links for issue/PR numbers ({cited}). "
            "Use plain bare GFM references (#123 or owner/repo#123) instead."
        )
    return tuple(errors)


def _check_key(check: dict[str, object]) -> tuple[str, str]:
    name = str(check.get("name") or check.get("context") or "unnamed check")
    return str(check.get("workflowName") or ""), name


def _is_status_context(check: dict[str, object]) -> bool:
    return str(check.get("__typename") or "") == "StatusContext" or (
        "state" in check and "status" not in check
    )


def _is_self_referential_check(check: dict[str, object]) -> bool:
    if _is_status_context(check):
        return False
    name = str(check.get("name") or "").strip()
    has_workflow = bool(str(check.get("workflowName") or "").strip())
    if name in _APP_SELF_REFERENTIAL_CHECKS:
        return not has_workflow
    if name in _WORKFLOW_SELF_REFERENTIAL_CHECKS:
        return has_workflow
    return False


def _check_error(check: dict[str, object]) -> tuple[str | None, bool]:
    """Return `(error, ran_ok)` for one CheckRun or StatusContext entry."""
    name = _check_key(check)[1]
    if _is_status_context(check):
        state = str(check.get("state") or "").upper()
        ok = state == "SUCCESS"
        return (None if ok else f"CI check {name!r} is {state or 'PENDING'}."), ok
    status = str(check.get("status") or "").upper()
    conclusion = str(check.get("conclusion") or "").upper()
    if status != "COMPLETED":
        return f"CI check {name!r} is {status or 'PENDING'}.", False
    if conclusion not in _OK_CONCLUSIONS:
        return f"CI check {name!r} finished with {conclusion or 'UNKNOWN'}.", False
    return None, conclusion != "SKIPPED"


def _valid_app_id(raw: object) -> int | None:
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0 else None


def _check_runs_pass_errors(context: str, runs: Sequence[dict[str, object]]) -> list[str]:
    errors: list[str] = []
    for check in runs:
        err, ran_ok = _check_error(check)
        if err is not None:
            errors.append(f"Required check {context!r} did not pass: {err}")
        elif not ran_ok:
            errors.append(f"Required check {context!r} was SKIPPED; required checks must pass.")
    return errors


def _unobserved_required_check_error(context: str) -> str:
    return (
        f"Required check {context!r} was not observed on this head "
        "(missing or legacy StatusContext unavailable via REST check runs)."
    )


def _pinned_required_check_errors(
    spec: RequiredCheck,
    folded: str,
    rollup: Sequence[dict[str, object]],
) -> list[str]:
    attributed = [
        check
        for check in rollup
        if not _is_status_context(check)
        and _check_key(check)[1].strip().casefold() == folded
        and _valid_app_id(check.get("appId")) == spec.integration_id
    ]
    if attributed:
        return _check_runs_pass_errors(spec.context, latest_runs(attributed))
    has_name = any(_check_key(check)[1].strip().casefold() == folded for check in rollup)
    if has_name:
        return [
            f"Required check {spec.context!r} (integration_id={spec.integration_id}) "
            "has no matching check run from the pinned app (unattributed or wrong appId)."
        ]
    return [_unobserved_required_check_error(spec.context)]


def _required_check_errors(
    pr: PullRequest,
    required_checks: Sequence[str | RequiredCheck],
    *,
    allow_draft: bool = False,
    authority_mode: str = "three_principal",
) -> list[str]:
    if not required_checks:
        return []
    exempt_policy_check = allow_draft is True and authority_mode == "review_quorum"
    rollup = list(pr.status_check_rollup)
    latest = latest_runs(rollup)
    errors: list[str] = []
    for item in required_checks:
        spec = RequiredCheck(context=item.strip()) if isinstance(item, str) else item
        folded = spec.context.strip().casefold()
        if not folded or folded in _REQUIRED_SELF_REFERENTIAL_CHECKS:
            continue
        if exempt_policy_check and folded == POLICY_CHECK_NAME.casefold():
            continue
        if spec.integration_id is not None:
            errors.extend(_pinned_required_check_errors(spec, folded, rollup))
            continue
        matched = [check for check in latest if _check_key(check)[1].strip().casefold() == folded]
        if not matched:
            errors.append(_unobserved_required_check_error(spec.context))
            continue
        errors.extend(_check_runs_pass_errors(spec.context, matched))
    return errors


def _check_errors(pr: PullRequest) -> list[str]:
    checks = latest_runs(list(pr.status_check_rollup))
    if not checks:
        return ["CI checks: no CI checks reported on this head."]
    errors: list[str] = []
    ran_ok = False
    for check in checks:
        err, ok = _check_error(check)
        if err is not None:
            errors.append(err)
        ran_ok = ran_ok or ok
    if not errors and not ran_ok:
        errors.append("CI checks: all checks were SKIPPED; nothing ran.")
    return errors


def author_login(item: dict[str, object]) -> str:
    """The login of a PR or review payload's author, or "" when it has none."""
    author = item.get("author")
    return (
        str(cast(dict[str, object], author).get("login") or "") if isinstance(author, dict) else ""
    )


def _latest_decisive_reviews(pr: PullRequest) -> dict[str, dict[str, object]]:
    latest: dict[str, dict[str, object]] = {}
    for item in sorted(pr.reviews, key=lambda r: str(r.get("submittedAt") or "")):
        login = author_login(item)
        if login and item.get("state") in ("APPROVED", "CHANGES_REQUESTED"):
            latest[login] = item
    return latest


def _approved_at_head(
    latest: dict[str, dict[str, object]],
    author: str,
    head: str,
    same_change: frozenset[str],
) -> bool:
    states = [
        (r.get("state"), cast(dict[str, object], r.get("commit") or {}))
        for login, r in latest.items()
        if login != author
    ]
    return all(state == "APPROVED" for state, _ in states) and any(
        commit.get("oid") == head or commit.get("oid") in same_change for _, commit in states
    )


def approved_commits(pr: PullRequest) -> list[str]:
    """Commits that non-author reviewers approved, for the caller to compare with the head."""
    oids = [
        str(cast(dict[str, object], r.get("commit") or {}).get("oid") or "")
        for r in pr.reviews
        if r.get("state") == "APPROVED" and author_login(r) not in ("", pr.author_login)
    ]
    return [oid for oid in oids if oid]


def carry_candidate(reviews: list[Review], *, author: str, head: str) -> Review | None:
    """The review App's approval to carry to `head`, if every reviewer's latest verdict allows it.

    Only an approval by the review App carries: one never dismissed (a repo that keeps stale
    approvals on push) or dismissed for a push. One dismissed by hand stays dismissed. Each
    reviewer other than the author counts by their latest verdict, dismissed or not, and any
    that requests changes blocks the carry.
    """
    latest: dict[str, Review] = {}
    for r in sorted(reviews, key=lambda r: r.submitted_at):
        if r.login not in ("", author) and r.state in ("APPROVED", "CHANGES_REQUESTED"):
            latest[r.login] = r
    if any(r.state == "CHANGES_REQUESTED" for r in latest.values()):
        return None
    app = latest.get(REVIEW_APP)
    if app is None or app.commit == head or app.dismissal == "hand":
        return None
    return app


def carried_review_body(review: Review, *, head: str, reviewed_id: str, head_id: str) -> str:
    """An auditable body: the original review and both patch-ids it was carried by."""
    return "\n".join(
        (
            "Reviewer: carried",
            "",
            f"Carried approval {review.url} from {review.commit} to {head}: the pull request's "
            "own change has the same `git patch-id --verbatim` at both commits.",
            "",
            f"- reviewed patch-id: {reviewed_id}",
            f"- head patch-id: {head_id}",
        )
    )


def ready_mergeability_error(pr: PullRequest) -> str | None:
    """Return an error unless mergeable is MERGEABLE and mergeStateStatus is ready-compatible."""
    mergeable = pr.mergeable.upper()
    state = pr.merge_state_status.upper()
    if mergeable == "CONFLICTING" or state == "DIRTY":
        error: str | None = (
            "PR has merge conflicts (mergeable is CONFLICTING); resolve conflicts first."
        )
    elif mergeable != "MERGEABLE":
        error = f"PR mergeability is {mergeable or 'UNKNOWN'}; must be MERGEABLE."
    elif state == "BEHIND":
        error = "Merge state is BEHIND; rebase onto the latest base branch first."
    elif state == "BLOCKED":
        error = (
            None
            if pr.review_decision.upper() == "REVIEW_REQUIRED"
            else (
                "Merge state is BLOCKED without REVIEW_REQUIRED; "
                "a required check, status context, or branch rule is blocking this PR."
            )
        )
    elif state == "DRAFT":
        error = None if pr.is_draft else "Merge state is DRAFT; cannot confirm PR is ready."
    elif state in {"CLEAN", "HAS_HOOKS"}:
        error = None
    else:
        error = f"Merge state is {state or 'UNKNOWN'}; cannot confirm PR is ready."
    return error


def merge_state_error(pr: PullRequest) -> str | None:
    """Return an error if `mergeable` is not MERGEABLE or `mergeStateStatus` is not CLEAN."""
    mergeable = pr.mergeable.upper()
    state = pr.merge_state_status.upper()
    if mergeable == "CONFLICTING" or state == "DIRTY":
        return "PR has merge conflicts (mergeable is CONFLICTING); resolve conflicts first."
    if mergeable != "MERGEABLE":
        return f"PR mergeability is {mergeable or 'UNKNOWN'}; must be MERGEABLE."
    if state != "CLEAN":
        return f"Merge state is {state or 'UNKNOWN'}; must be CLEAN."
    return ready_mergeability_error(pr)


def check_review_authority(
    *,
    event: str,
    authority_mode: str,
    as_check_run: bool = False,
) -> str | None:
    """Enforce review authority across three_principal and review_quorum modes.

    In ``three_principal`` mode (Model 0023), github_app review principals cannot post native
    ``APPROVE`` PR reviews and must post the ``tau / review`` Check Run instead.
    In ``review_quorum`` mode (Model 0026, #772), github_app review principals may post native
    GitHub PR reviews (``APPROVE``, ``REQUEST_CHANGES``, ``COMMENT``) as ``group.tier_1``
    reviewers in Draft as well as Check Runs, because ``tau / policy`` and GitHub's
    ``required_approving_review_count >= 2`` jointly enforce human merge sovereignty.
    """
    if authority_mode not in VALID_AUTHORITY_MODES:
        return (
            f"Invalid authority_mode {authority_mode!r}; "
            f"expected one of {sorted(VALID_AUTHORITY_MODES)}."
        )
    if event not in VALID_REVIEW_EVENTS:
        return f"Invalid review event {event!r}; expected one of {sorted(VALID_REVIEW_EVENTS)}."
    if authority_mode == "three_principal" and event == "APPROVE" and not as_check_run:
        return (
            "Model 0023 (inv_human_sovereignty): github_app review principals cannot post "
            f"APPROVE reviews in three_principal mode; post the {REVIEW_CHECK_NAME!r} "
            "Check Run with --check-run instead."
        )
    return None


def _insert_principal_mapping(
    mapping: dict[str, str],
    seen_lower: set[str],
    login: str,
    principal_id: str,
) -> None:
    lowered = login.lower()
    if lowered in seen_lower:
        raise ValueError(f"Duplicate or conflicting principal mapping for login {login!r}.")
    seen_lower.add(lowered)
    mapping[login] = principal_id


def parse_principal_map(entries: Sequence[str] | None) -> dict[str, str]:
    """Parse repeatable `login=principal_id` CLI mappings deterministically."""
    mapping: dict[str, str] = {}
    seen_lower: set[str] = set()
    if not entries:
        return mapping
    for raw in entries:
        if "=" not in raw:
            raise ValueError(f"Invalid principal mapping {raw!r}; expected LOGIN=PRINCIPAL_ID.")
        lhs, rhs = raw.split("=", 1)
        login = lhs.strip()
        principal_id = rhs.strip()
        if not login or not principal_id:
            raise ValueError(
                f"Invalid principal mapping {raw!r}; expected non-empty LOGIN=PRINCIPAL_ID."
            )
        _insert_principal_mapping(mapping, seen_lower, login, principal_id)
    return mapping


def _parse_principal_map_mapping(raw: Mapping[object, object]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    seen_lower: set[str] = set()
    for k, v in raw.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise ValueError(
                f"Invalid pr.principal_map entry {k!r}={v!r}; expected non-empty strings."
            )
        login = k.strip()
        principal_id = v.strip()
        if not login or not principal_id:
            raise ValueError(
                f"Invalid pr.principal_map entry {k!r}={v!r}; expected non-empty strings."
            )
        _insert_principal_mapping(mapping, seen_lower, login, principal_id)
    return mapping


def parse_principal_map_config(raw: object) -> dict[str, str]:
    """Parse configured `pr.principal_map` from a TOML table, sequence, or delimited string."""
    if raw is None:
        return {}
    if isinstance(raw, str):
        entries = [part.strip() for part in re.split(r"[,\n]", raw) if part.strip()]
        return parse_principal_map(entries)
    if isinstance(raw, Mapping):
        return _parse_principal_map_mapping(cast(Mapping[object, object], raw))
    if isinstance(raw, Sequence):
        items = list(cast(Sequence[object], raw))
        if not all(isinstance(entry, str) for entry in items):
            raise ValueError(
                "Invalid pr.principal_map sequence entry; expected LOGIN=PRINCIPAL_ID string."
            )
        return parse_principal_map(cast(list[str], items))
    raise ValueError(
        f"Invalid pr.principal_map value of type {type(raw).__name__}; "
        "expected mapping, sequence of LOGIN=PRINCIPAL_ID, or comma-separated string."
    )


def _snapshot_status(pr: PullRequest) -> PrLifecycleStatus:
    state = pr.state.strip().upper()
    if state == "MERGED":
        return "merged"
    if state == "CLOSED":
        return "unopened"
    return "draft" if pr.is_draft else "ready"


def _failed_check_errors_for_list(checks: Sequence[dict[str, object]]) -> list[str]:
    errors: list[str] = []
    for check in checks:
        name = _check_key(check)[1]
        if _is_status_context(check):
            state = str(check.get("state") or "").upper()
            if state in {"FAILURE", "ERROR"}:
                errors.append(f"CI check {name!r} is {state}.")
            continue
        status = str(check.get("status") or "").upper()
        conclusion = str(check.get("conclusion") or "").upper()
        if status == "COMPLETED" and conclusion not in _OK_CONCLUSIONS:
            errors.append(f"CI check {name!r} finished with {conclusion or 'UNKNOWN'}.")
    return errors


def _classify_check_for_ready_guard(check: dict[str, object]) -> tuple[bool, bool, bool]:
    """Return `(failed, passed, in_progress)` for one check entry."""
    if _is_status_context(check):
        state = str(check.get("state") or "").upper()
        failed = state in {"FAILURE", "ERROR"}
        passed = state == "SUCCESS"
        return failed, passed, not failed and not passed
    status = str(check.get("status") or "").upper()
    conclusion = str(check.get("conclusion") or "").upper()
    if status != "COMPLETED":
        return False, False, True
    failed = conclusion not in _OK_CONCLUSIONS
    return failed, not failed and conclusion != "SKIPPED", False


def _is_ci_green_ignoring_in_progress(checks: Sequence[dict[str, object]]) -> bool:
    has_passed = False
    has_in_progress = False
    for check in checks:
        failed, passed, in_progress = _classify_check_for_ready_guard(check)
        if failed:
            return False
        has_passed = has_passed or passed
        has_in_progress = has_in_progress or in_progress
    return not checks or has_passed or has_in_progress


def _is_ci_green_for_snapshot(
    pr: PullRequest,
    *,
    ignore_in_progress: bool,
) -> bool:
    checks = [
        check
        for check in latest_runs(list(pr.status_check_rollup))
        if not _is_self_referential_check(check)
    ]
    if ignore_in_progress:
        return _is_ci_green_ignoring_in_progress(checks)
    if not checks:
        return False
    ran_ok = False
    for check in checks:
        err, ok = _check_error(check)
        if err is not None:
            return False
        ran_ok = ran_ok or ok
    return ran_ok


def _normalize_principal_map(principal_map: Mapping[str, str] | None) -> dict[str, str]:
    if not principal_map:
        return {}
    return {login.strip().lower(): principal_id for login, principal_id in principal_map.items()}


def _resolve_principal_id(login: str, normalized_map: Mapping[str, str]) -> str:
    return normalized_map.get(login.lower(), login)


def _extract_principal_reviews(
    pr: PullRequest,
    principal_map: Mapping[str, str],
) -> tuple[PrincipalReview, ...]:
    normalized_map = _normalize_principal_map(principal_map)
    decisive: list[tuple[str, int, str, str, ReviewVerdict]] = []
    for item in pr.reviews:
        state = str(item.get("state") or "").upper()
        if state not in ("APPROVED", "CHANGES_REQUESTED"):
            continue
        login = author_login(item).strip()
        if not login:
            continue
        commit = item.get("commit")
        head_id = (
            str(cast(dict[str, object], commit).get("oid") or "").strip()
            if isinstance(commit, dict)
            else ""
        )
        submitted_at = str(item.get("submittedAt") or "")
        verdict: ReviewVerdict = "APPROVED" if state == "APPROVED" else "CHANGES_REQUESTED"
        tie_rank = 1 if verdict == "CHANGES_REQUESTED" else 0
        mapped_principal = _resolve_principal_id(login, normalized_map)
        decisive.append((submitted_at, tie_rank, mapped_principal, head_id, verdict))
    decisive.sort(key=lambda entry: (entry[0], entry[1], entry[2], entry[3]))
    return tuple(
        PrincipalReview(
            principal_id=mapped_principal,
            verdict=verdict,
            head_id=head_id,
            seq=seq,
        )
        for seq, (_, _, mapped_principal, head_id, verdict) in enumerate(decisive, start=1)
    )


def pr_to_review_snapshot(  # noqa: PLR0913
    pr: PullRequest,
    *,
    principal_map: Mapping[str, str] | None = None,
    same_change_heads: frozenset[str] = frozenset(),
    changed_files: Sequence[str] | None = None,
    unresolved_decisions: int = 0,
    merge_method: MergeMethod | None = None,
    head_order: Mapping[str, int] | None = None,
    ignore_in_progress: bool = False,
) -> PrReviewSnapshot:
    """Bridge a GitHub `PullRequest` snapshot into a pure `PrReviewSnapshot` (#772)."""
    normalized_map = _normalize_principal_map(principal_map)
    raw_author = pr.author_login.strip()
    mapped_author = _resolve_principal_id(raw_author, normalized_map)
    files = (
        tuple(changed_files)
        if changed_files is not None
        else tuple(str(entry.get("path") or "") for entry in pr.files if entry.get("path"))
    )
    open_threads = (
        pr.unresolved_threads
        if isinstance(pr.unresolved_threads, int) and not isinstance(pr.unresolved_threads, bool)
        else -1
    )
    return PrReviewSnapshot(
        status=_snapshot_status(pr),
        author=mapped_author,
        head_id=pr.head_ref_oid.strip(),
        ci_green=_is_ci_green_for_snapshot(pr, ignore_in_progress=ignore_in_progress),
        open_threads=open_threads,
        unresolved_decisions=unresolved_decisions,
        reviews=_extract_principal_reviews(pr, normalized_map),
        changed_files=files,
        same_change_heads=same_change_heads,
        stacked=pr.base_ref_name != PROTECTED_BASE,
        merge_method=merge_method,
        head_order=head_order,
    )


def _evaluate_review_quorum(  # noqa: PLR0913
    pr: PullRequest,
    *,
    transition: Literal["draft_to_ready", "ready_to_merge"],
    review_policy: ReviewPolicySpec,
    review_groups: Mapping[str, ReviewGroupSpec],
    principals: Mapping[str, PrincipalSpec] | None,
    principal_map: Mapping[str, str] | None,
    same_change: frozenset[str],
    changed_files: Sequence[str] | None,
    unresolved_decisions: int,
    merge_method: MergeMethod | None,
    head_order: Mapping[str, int] | None,
    ignore_in_progress: bool,
) -> list[str]:
    snapshot = pr_to_review_snapshot(
        pr,
        principal_map=principal_map,
        same_change_heads=same_change,
        changed_files=changed_files,
        unresolved_decisions=unresolved_decisions,
        merge_method=merge_method,
        head_order=head_order,
        ignore_in_progress=ignore_in_progress,
    )
    evaluation = (
        evaluate_draft_to_ready(review_policy, review_groups, snapshot, principals=principals)
        if transition == "draft_to_ready"
        else evaluate_ready_to_merge(review_policy, review_groups, snapshot, principals=principals)
    )
    return list(evaluation.errors)


def _is_review_app_check_run(check: dict[str, object]) -> bool:
    if str(check.get("__typename") or "") == "StatusContext":
        return False
    if "state" in check and "status" not in check:
        return False
    if check.get("workflowName"):
        return False
    return str(check.get("name") or "") == REVIEW_CHECK_NAME


def _has_review_check_pass(pr: PullRequest) -> bool:
    matched = [
        check
        for check in latest_runs(list(pr.status_check_rollup))
        if _is_review_app_check_run(check)
    ]
    if not matched:
        return False
    return all(
        str(check.get("status") or "").upper() == "COMPLETED"
        and str(check.get("conclusion") or "").upper() == "SUCCESS"
        for check in matched
    )


def _review_gate_errors(
    pr: PullRequest,
    *,
    head: str,
    same_change: frozenset[str],
    allow_draft: bool,
) -> list[str]:
    decision = pr.review_decision.upper()
    latest = _latest_decisive_reviews(pr)
    if decision == "CHANGES_REQUESTED" or any(
        review.get("state") == "CHANGES_REQUESTED" for review in latest.values()
    ):
        return [
            "Review decision is CHANGES_REQUESTED; the PR needs a current approval "
            "(GitHub can report NONE while a review thread is unresolved)."
        ]
    stacked = pr.base_ref_name != PROTECTED_BASE
    human_approved = decision == "APPROVED" or (
        stacked and not decision and _approved_at_head(latest, pr.author_login, head, same_change)
    )
    errors: list[str] = []
    if not _has_review_check_pass(pr):
        errors.append(
            f"Model 0023: required {REVIEW_CHECK_NAME!r} Check Run has not passed on this head."
        )
    if not allow_draft and not human_approved:
        errors.append(
            f"Model 0023 (inv_human_sovereignty): Review decision is {decision or 'NONE'}; "
            "a human APPROVED review is required before merge."
        )
    return errors


def _evaluate_standard_pr(
    pr: PullRequest,
    *,
    head: str,
    same_change: frozenset[str],
    allow_draft: bool,
) -> list[str]:
    errors = _review_gate_errors(
        pr,
        head=head,
        same_change=same_change,
        allow_draft=allow_draft,
    )
    threads = pr.unresolved_threads
    if not isinstance(threads, int) or threads:
        errors.append(f"PR has {threads} unresolved review thread(s); resolve them first.")
    errors.extend(_check_errors(pr))
    if not allow_draft and pr.is_draft:
        errors.append("PR is still a draft; mark it ready for review before merging.")
    return errors


def _check_run_summary_text(check: Mapping[str, object]) -> str | None:
    output = check.get("output")
    if isinstance(output, Mapping):
        summary = str(cast(Mapping[str, object], output).get("summary") or "").strip()
        if summary:
            return summary
    for key in ("summary", "text", "body"):
        raw = str(check.get(key) or "").strip()
        if raw:
            return raw
    return None


def _pinned_review_app_ids(required_checks: Sequence[str | RequiredCheck]) -> frozenset[int]:
    return frozenset(
        spec.integration_id
        for spec in required_checks
        if isinstance(spec, RequiredCheck)
        and spec.context == REVIEW_CHECK_NAME
        and spec.integration_id is not None
    )


def _extract_review_check(
    pr: PullRequest,
    *,
    required_checks: Sequence[str | RequiredCheck] = (),
    require_head_sha: bool = False,
) -> tuple[str, str | None] | None:
    head = pr.head_ref_oid.strip().lower()
    pinned_ids = _pinned_review_app_ids(required_checks)
    candidates = [
        check
        for check in pr.status_check_rollup
        if _is_review_app_check_run(check) and (not pinned_ids or check.get("appId") in pinned_ids)
    ]
    for check in latest_runs(candidates):
        check_head = str(check.get("headSha") or "").strip().lower()
        head_ok = (
            bool(head) and check_head == head
            if require_head_sha
            else (not head or not check_head or check_head == head)
        )
        is_current_pass = (
            str(check.get("status") or "").upper() == "COMPLETED"
            and str(check.get("conclusion") or "").upper() == "SUCCESS"
            and head_ok
        )
        if not is_current_pass:
            return None
        if summary := _check_run_summary_text(check):
            raw_slug = str(check.get("appSlug") or "").strip()
            return summary, (raw_slug or None)
    return None


def _review_author_login(review: Mapping[str, object]) -> str:
    author = review.get("author")
    if not isinstance(author, Mapping):
        return ""
    return str(cast(Mapping[str, object], author).get("login") or "").strip()


def _review_commit_oid(review: Mapping[str, object]) -> str:
    commit = review.get("commit")
    if not isinstance(commit, Mapping):
        return ""
    return str(cast(Mapping[str, object], commit).get("oid") or "").strip().lower()


def policy_verdict_principals(
    review_policy: ReviewPolicySpec,
    review_groups: Mapping[str, ReviewGroupSpec],
) -> frozenset[str]:
    """Return principal IDs authorized to author structured verdict records for a policy."""
    members: set[str] = set()
    for quorum in review_policy.draft_to_ready.quorums:
        group = review_groups.get(quorum.group)
        if group is not None:
            members.update(group.members)
    return frozenset(members)


def _latest_decisive_review_states(pr: PullRequest) -> dict[str, str]:
    ordered = sorted(pr.reviews, key=lambda r: str(r.get("submittedAt") or ""))
    latest: dict[str, str] = {}
    for review in ordered:
        state = str(review.get("state") or "").upper()
        if state in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED") and (
            login := _review_author_login(review)
        ):
            latest[login.lower()] = state
    return latest


def _eligible_approved_review(
    review: Mapping[str, object],
    *,
    pr_author: str,
    accepted: set[str],
    latest_states: Mapping[str, str],
    allowed_principals: frozenset[str] | None,
    principal_map: Mapping[str, str],
) -> tuple[str, str] | None:
    login = _review_author_login(review)
    eligible = (
        str(review.get("state") or "").upper() == "APPROVED"
        and bool(login)
        and (not pr_author or login.lower() != pr_author)
        and latest_states.get(login.lower()) == "APPROVED"
        and (
            allowed_principals is None
            or _resolve_principal_id(login, principal_map) in allowed_principals
        )
        and (not accepted or _review_commit_oid(review) in accepted)
    )
    if not eligible:
        return None
    body = str(review.get("body") or "").strip()
    return (body, login) if body else None


def _extract_current_head_review(
    pr: PullRequest,
    *,
    same_change: frozenset[str] = frozenset(),
    allowed_principals: frozenset[str] | None = None,
    principal_map: Mapping[str, str] | None = None,
) -> tuple[str, str] | None:
    head = pr.head_ref_oid.strip().lower()
    accepted: set[str] = {sha.strip().lower() for sha in same_change if sha.strip()}
    if head:
        accepted.add(head)
    pr_author = pr.author_login.strip().lower()
    latest_states = _latest_decisive_review_states(pr)
    mapping = _normalize_principal_map(principal_map)
    ordered = sorted(pr.reviews, key=lambda r: str(r.get("submittedAt") or ""))
    fallback: tuple[str, str] | None = None
    for review in reversed(ordered):
        match = _eligible_approved_review(
            review,
            pr_author=pr_author,
            accepted=accepted,
            latest_states=latest_states,
            allowed_principals=allowed_principals,
            principal_map=mapping,
        )
        if match is None:
            continue
        parsed, _ = parse_verdict_record(match[0])
        if parsed is not None:
            return match
        if fallback is None:
            fallback = match
    return fallback


_REVIEWER_HEADER_RE = re.compile(r"^Reviewer:\s*(.+?)\s*$", re.IGNORECASE)


def _normalize_principal_login(login: str) -> str:
    lowered = login.strip().lower()
    return lowered[:-5] if lowered.endswith("[bot]") else lowered


def _reviewer_header_error(body: str, *, expected_model: str, pr_number: int) -> str | None:
    lines = body.lstrip("\ufeff").splitlines()
    first_line = lines[0].strip() if lines else ""
    match = _REVIEWER_HEADER_RE.fullmatch(first_line)
    if match is None:
        return (
            f"PR #{pr_number}: review body must open with 'Reviewer: <model>' on line 1 "
            f"matching verdict record reviewer {expected_model!r}"
        )
    header_val = match.group(1).strip()
    if header_val.lower() == "carried":
        return f"PR #{pr_number}: carried reviewer attribution ('Reviewer: carried') is not allowed"
    if header_val.lower() != expected_model.strip().lower():
        return (
            f"PR #{pr_number}: 'Reviewer:' header {header_val!r} does not match "
            f"verdict record reviewer {expected_model!r}"
        )
    return None


def _verdict_record_mismatch_fields(
    expected: VerdictRecord,
    actual: VerdictRecord,
) -> tuple[str, ...]:
    fields: list[str] = []
    if actual.pr_number != expected.pr_number:
        fields.append("pr_number")
    if actual.head_sha != expected.head_sha:
        fields.append("head_sha")
    if actual.pr_body_sha256 != expected.pr_body_sha256:
        fields.append("pr_body_sha256")
    if actual.reviewer.strip().lower() != expected.reviewer.strip().lower():
        fields.append("reviewer")
    if actual.verdict != expected.verdict:
        fields.append("verdict")
    if not fields and actual != expected:
        fields.append("verdict_payload")
    return tuple(fields)


def _review_app_login(check_app_slug: str | None) -> str:
    slug = (check_app_slug or "").strip()
    return slug if slug else REVIEW_APP


def _is_review_app_head_review(
    review: Mapping[str, object],
    *,
    review_app_norm: str,
    pr_author_norm: str,
    head: str,
) -> bool:
    login_norm = _normalize_principal_login(_review_author_login(review))
    if not login_norm or login_norm != review_app_norm or login_norm == pr_author_norm:
        return False
    return bool(head) and _review_commit_oid(review) == head


def _latest_review_app_timeline_review(
    pr: PullRequest,
    *,
    review_app_login: str,
) -> tuple[str, str | None]:
    """Return `(status, body)` for the latest exact-head verdict review from `review_app_login`."""
    head = pr.head_ref_oid.strip().lower()
    pr_author_norm = _normalize_principal_login(pr.author_login)
    review_app_norm = _normalize_principal_login(review_app_login)
    ordered = sorted(pr.reviews, key=lambda r: str(r.get("submittedAt") or ""))
    latest_plain: str | None = None
    for review in reversed(ordered):
        if not _is_review_app_head_review(
            review, review_app_norm=review_app_norm, pr_author_norm=pr_author_norm, head=head
        ):
            continue
        state = str(review.get("state") or "").upper()
        if state == "CHANGES_REQUESTED":
            return "superseded", None
        body = str(review.get("body") or "").strip()
        if state not in ("COMMENTED", "COMMENT") or not body:
            continue
        parsed, parse_errs = parse_verdict_record(body)
        if not parse_errs and parsed is not None:
            return "verdict", body
        if latest_plain is None:
            latest_plain = body
    return ("comment", latest_plain) if latest_plain is not None else ("missing", None)


def _validate_three_principal_timeline_review(
    pr: PullRequest,
    *,
    pr_number: int,
    check_record: VerdictRecord,
    review_app_login: str,
) -> list[str]:
    status, body = _latest_review_app_timeline_review(pr, review_app_login=review_app_login)
    head = pr.head_ref_oid.strip().lower()
    error: str | None = None
    if status == "superseded":
        error = (
            f"PR #{pr_number}: latest exact-head review from {review_app_login!r} is "
            "CHANGES_REQUESTED and supersedes prior verdict"
        )
    elif status == "missing" or body is None:
        error = (
            f"PR #{pr_number}: three_principal mode requires a visible exact-head COMMENT PR "
            f"review from {review_app_login!r} at {head!r} matching {REVIEW_CHECK_NAME!r} "
            "(check-run-only review is not allowed)"
        )
    elif status == "comment":
        _, errs = parse_verdict_record(body)
        detail = "; ".join(errs) if errs else "missing structured verdict record"
        error = (
            f"PR #{pr_number}: visible exact-head COMMENT PR review from {review_app_login!r} "
            f"lacks a valid structured verdict record matching {REVIEW_CHECK_NAME!r}: {detail}"
        )
    else:
        latest_parsed, _ = parse_verdict_record(body)
        if latest_parsed != check_record:
            diff_fields = (
                ", ".join(_verdict_record_mismatch_fields(check_record, latest_parsed))
                if latest_parsed is not None
                else "verdict_payload"
            )
            error = (
                f"PR #{pr_number}: visible exact-head COMMENT PR review from {review_app_login!r} "
                f"does not match {REVIEW_CHECK_NAME!r} verdict record (mismatched: {diff_fields})"
            )
        else:
            error = _reviewer_header_error(
                body, expected_model=check_record.reviewer, pr_number=pr_number
            )
    return [error] if error is not None else []


def _check_record_attribution_error(
    check_summary: str,
    check_record: VerdictRecord,
    *,
    pr_number: int,
) -> str | None:
    if check_record.reviewer.strip().lower() == "carried":
        return (
            f"PR #{pr_number}: carried reviewer attribution ('carried') is not allowed "
            f"in {REVIEW_CHECK_NAME!r}"
        )
    return _reviewer_header_error(
        check_summary, expected_model=check_record.reviewer, pr_number=pr_number
    )


def _validate_three_principal_verdict_record(
    pr: PullRequest,
    *,
    pr_number: int,
    review_check: tuple[str, str | None] | None,
    expected_reviewer: str | None,
    required_lenses: Sequence[AttackLensId],
    requires_red_team: bool,
) -> list[str]:
    if review_check is None:
        lenses_text = ", ".join(required_lenses) or "none"
        return [
            f"PR #{pr_number}: missing structured verdict record on current head "
            f"{pr.head_ref_oid.strip()!r} (required lenses: {lenses_text})"
        ]
    check_summary, check_app_slug = review_check
    check_errors = list(
        validate_verdict_record(
            check_summary,
            pr_number=pr_number,
            head_sha=pr.head_ref_oid,
            pr_author=pr.author_login,
            expected_reviewer=expected_reviewer,
            pr_body=pr.body,
            required_lenses=required_lenses,
            requires_red_team=requires_red_team,
            require_approve=True,
            same_change_heads=frozenset(),
        )
    )
    if check_errors:
        return check_errors
    check_record, parse_errs = parse_verdict_record(check_summary)
    if check_record is None:
        return list(parse_errs) or [f"PR #{pr_number}: missing structured verdict record"]
    attr_err = _check_record_attribution_error(check_summary, check_record, pr_number=pr_number)
    return (
        [attr_err]
        if attr_err is not None
        else _validate_three_principal_timeline_review(
            pr,
            pr_number=pr_number,
            check_record=check_record,
            review_app_login=_review_app_login(check_app_slug),
        )
    )


def validate_pr_verdict_record(  # noqa: PLR0913
    pr: PullRequest,
    *,
    pr_number: int,
    system_model: SystemModel | None = None,
    expected_reviewer: str | None = None,
    changed_files: Sequence[str] | None = None,
    same_change: frozenset[str] = frozenset(),
    required_checks: Sequence[str | RequiredCheck] = (),
    authority_mode: str = "three_principal",
    allowed_principals: frozenset[str] | None = None,
    principal_map: Mapping[str, str] | None = None,
) -> list[str]:
    """Validate the structured verdict record on a PR using the canonical validator (#535)."""
    if authority_mode not in VALID_AUTHORITY_MODES:
        return [
            f"Unsupported authority_mode {authority_mode!r}; "
            f"expected one of {sorted(VALID_AUTHORITY_MODES)}"
        ]
    paths = (
        tuple(changed_files)
        if changed_files is not None
        else tuple(str(entry.get("path") or "") for entry in pr.files if entry.get("path"))
    )
    selection = select_attack_lenses(paths, model=system_model)
    review_check = _extract_review_check(
        pr,
        required_checks=required_checks,
        require_head_sha=(authority_mode == "three_principal"),
    )
    if authority_mode == "three_principal":
        return _validate_three_principal_verdict_record(
            pr,
            pr_number=pr_number,
            review_check=review_check,
            expected_reviewer=expected_reviewer,
            required_lenses=selection.lens_ids,
            requires_red_team=selection.requires_red_team,
        )
    check_summary = review_check[0] if review_check is not None else None
    review_match = (
        None
        if check_summary is not None
        else _extract_current_head_review(
            pr,
            same_change=same_change,
            allowed_principals=allowed_principals,
            principal_map=principal_map,
        )
    )
    candidate_body = (
        check_summary
        if check_summary is not None
        else (review_match[0] if review_match is not None else None)
    )
    effective_reviewer = expected_reviewer or (
        review_match[1] if review_match is not None else None
    )
    if candidate_body is None:
        lenses_text = ", ".join(selection.lens_ids) or "none"
        return [
            f"PR #{pr_number}: missing structured verdict record on current head "
            f"{pr.head_ref_oid.strip()!r} (required lenses: {lenses_text})"
        ]
    return list(
        validate_verdict_record(
            candidate_body,
            pr_number=pr_number,
            head_sha=pr.head_ref_oid,
            pr_author=pr.author_login,
            expected_reviewer=effective_reviewer,
            pr_body=pr.body,
            required_lenses=selection.lens_ids,
            requires_red_team=selection.requires_red_team,
            require_approve=True,
            same_change_heads=same_change,
        )
    )


def evaluate_pr(  # noqa: PLR0913
    pr: PullRequest,
    *,
    allow_draft: bool,
    same_change: frozenset[str] = frozenset(),
    ladder_report: LadderReport | None = None,
    changed_files: Sequence[str] | None = None,
    authority_mode: str = "three_principal",
    review_policy: ReviewPolicySpec | None = None,
    review_groups: Mapping[str, ReviewGroupSpec] | None = None,
    principals: Mapping[str, PrincipalSpec] | None = None,
    principal_map: Mapping[str, str] | None = None,
    unresolved_decisions: int = 0,
    merge_method: MergeMethod | None = None,
    head_order: Mapping[str, int] | None = None,
    required_checks: Sequence[str | RequiredCheck] = (),
    pr_number: int | None = None,
    system_model: SystemModel | None = None,
    body_profile: str = DEFAULT_PR_BODY_PROFILE,
) -> list[str]:
    """Errors that block a PR, read from GitHub's own verdicts at its head.

    GitHub's `reviewDecision` already applies the ruleset: it is APPROVED only when a current
    approval exists, stale approvals are dismissed and no reviewer still requests changes. It is
    null for a stacked layer, whose base isn't protected, so approvals there are read from
    the reviews. A reviewer's latest change request and unresolved review threads block on
    any base.
    """
    if authority_mode not in VALID_AUTHORITY_MODES or body_profile not in VALID_PR_BODY_PROFILES:
        return (
            [
                f"Unsupported authority_mode {authority_mode!r}; "
                f"expected one of {sorted(VALID_AUTHORITY_MODES)}"
            ]
            if authority_mode not in VALID_AUTHORITY_MODES
            else [_body_profile_error(body_profile) or ""]
        )
    head = pr.head_ref_oid.strip()
    if not head:
        return ["PR payload has no head SHA; cannot pin the merge."]
    if authority_mode == "review_quorum" and (review_policy is None or review_groups is None):
        return ["Model 0026 (review_quorum): review_policy and review_groups are required."]
    files = (
        tuple(changed_files)
        if changed_files is not None
        else tuple(str(entry.get("path") or "") for entry in pr.files if entry.get("path"))
    )
    if (
        authority_mode == "review_quorum"
        and review_policy is not None
        and review_groups is not None
    ):
        errors = _evaluate_review_quorum(
            pr,
            transition="draft_to_ready" if allow_draft else "ready_to_merge",
            review_policy=review_policy,
            review_groups=review_groups,
            principals=principals,
            principal_map=principal_map,
            same_change=same_change,
            changed_files=files,
            unresolved_decisions=unresolved_decisions,
            merge_method=merge_method,
            head_order=head_order,
            ignore_in_progress=False,
        )
    else:
        errors = _evaluate_standard_pr(
            pr,
            head=head,
            same_change=same_change,
            allow_draft=allow_draft,
        )
    errors.extend(
        _required_check_errors(
            pr,
            required_checks,
            allow_draft=allow_draft,
            authority_mode=authority_mode,
        )
    )
    errors.extend(pr_body_errors(pr.body, changed_files=files, body_profile=body_profile))
    if pr_number is not None:
        allowed_verdict_principals = (
            policy_verdict_principals(review_policy, review_groups)
            if authority_mode == "review_quorum"
            and review_policy is not None
            and review_groups is not None
            else None
        )
        errors.extend(
            validate_pr_verdict_record(
                pr,
                pr_number=pr_number,
                system_model=system_model,
                changed_files=files,
                same_change=same_change,
                required_checks=required_checks,
                authority_mode=authority_mode,
                allowed_principals=allowed_verdict_principals,
                principal_map=principal_map,
            )
        )
    if ladder_report is not None and (ladder_err := ladder_freshness_error(ladder_report, head)):
        errors.append(ladder_err)
    return errors


def require_draft_pr(draft: bool) -> str | None:
    """Refuse opening a non-draft PR; PRs must start as drafts until CI and review pass (#594)."""
    if draft:
        return None
    return (
        "Pull requests must be opened as drafts (`--draft`); "
        "use `tau pr ready <pr>` after CI and review pass."
    )


def _failed_check_errors(pr: PullRequest) -> list[str]:
    """Return errors for completed CI checks that failed on head (ignoring in-progress runs)."""
    return _failed_check_errors_for_list(latest_runs(list(pr.status_check_rollup)))


def _evaluate_standard_ready_guard(
    pr: PullRequest,
    *,
    head: str,
    same_change: frozenset[str],
) -> list[str]:
    errors = _review_gate_errors(
        pr,
        head=head,
        same_change=same_change,
        allow_draft=True,
    )
    threads = pr.unresolved_threads
    if not isinstance(threads, int) or threads:
        errors.append(f"PR has {threads} unresolved review thread(s); resolve them first.")
    errors.extend(_failed_check_errors(pr))
    return errors


def _ready_guard_precheck(
    pr: PullRequest,
    *,
    authority_mode: str,
    body_profile: str,
    review_policy: ReviewPolicySpec | None,
    review_groups: Mapping[str, ReviewGroupSpec] | None,
) -> list[str] | None:
    result: list[str] | None = None
    if authority_mode not in VALID_AUTHORITY_MODES:
        result = [
            f"Unsupported authority_mode {authority_mode!r}; "
            f"expected one of {sorted(VALID_AUTHORITY_MODES)}"
        ]
    elif (profile_err := _body_profile_error(body_profile)) is not None:
        result = [profile_err]
    elif pr.is_draft:
        result = []
    elif not pr.head_ref_oid.strip():
        result = ["PR payload has no head SHA; cannot verify non-draft PR readiness."]
    elif authority_mode == "review_quorum" and (review_policy is None or review_groups is None):
        result = ["Model 0026 (review_quorum): review_policy and review_groups are required."]
    return result


def evaluate_ready_guard(  # noqa: PLR0913
    pr: PullRequest,
    *,
    same_change: frozenset[str] = frozenset(),
    authority_mode: str = "three_principal",
    review_policy: ReviewPolicySpec | None = None,
    review_groups: Mapping[str, ReviewGroupSpec] | None = None,
    principals: Mapping[str, PrincipalSpec] | None = None,
    principal_map: Mapping[str, str] | None = None,
    unresolved_decisions: int = 0,
    changed_files: Sequence[str] | None = None,
    head_order: Mapping[str, int] | None = None,
    pr_number: int | None = None,
    system_model: SystemModel | None = None,
    body_profile: str = DEFAULT_PR_BODY_PROFILE,
) -> list[str]:
    """Fail closed when a non-draft PR lacks required review approval or has failing CI (#594).

    Draft PRs pass immediately. Non-draft PRs must have a current review approval (or passing
    `tau / review` Check Run in `three_principal` mode, or satisfied `draft_to_ready` quorums
    in `review_quorum` mode), zero unresolved threads, and no completed failing CI checks.
    In-progress checks are ignored so the CI job never deadlocks on itself or sibling jobs.
    """
    precheck = _ready_guard_precheck(
        pr,
        authority_mode=authority_mode,
        body_profile=body_profile,
        review_policy=review_policy,
        review_groups=review_groups,
    )
    if precheck is not None:
        return precheck
    head = pr.head_ref_oid.strip()
    if (
        authority_mode == "review_quorum"
        and review_policy is not None
        and review_groups is not None
    ):
        errors = _evaluate_review_quorum(
            pr,
            transition="draft_to_ready",
            review_policy=review_policy,
            review_groups=review_groups,
            principals=principals,
            principal_map=principal_map,
            same_change=same_change,
            changed_files=changed_files,
            unresolved_decisions=unresolved_decisions,
            merge_method=None,
            head_order=head_order,
            ignore_in_progress=True,
        )
    else:
        errors = _evaluate_standard_ready_guard(
            pr,
            head=head,
            same_change=same_change,
        )
    if pr_number is not None:
        allowed_verdict_principals = (
            policy_verdict_principals(review_policy, review_groups)
            if authority_mode == "review_quorum"
            and review_policy is not None
            and review_groups is not None
            else None
        )
        errors.extend(
            validate_pr_verdict_record(
                pr,
                pr_number=pr_number,
                system_model=system_model,
                changed_files=changed_files,
                same_change=same_change,
                authority_mode=authority_mode,
                allowed_principals=allowed_verdict_principals,
                principal_map=principal_map,
            )
        )
    if errors:
        errors.append(
            "Non-draft PR is not ready for review; convert back to draft "
            "(`gh pr ready --undo`) until CI and review pass, then run `tau pr ready <pr>`."
        )
    return errors
