"""Pure evaluation of #550/#551 Spine & Outbound Enforcement Gates (a)-(d)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

GateCMode = Literal["advisory", "enforce"]
OutboundKind = Literal["issue", "pr", "comment", "commit", "push"]

# Stage 3 condition: Gate (c) stays advisory until held-out >=95% precision + recall is verified.
DEFAULT_GATE_C_MODE: GateCMode = "advisory"

STATEFUL_SUBSYSTEM_MARKERS = (
    "bus",
    "journal",
    "dashboard",
    "lane",
    "pr_gate",
    "spine_gate",
    "hook",
    "release",
    "genserver",
    "liveview",
)

_MODEL_LINK_RE = re.compile(r"\bdocs/models/[A-Za-z0-9._/-]+\.md\b")
_SPEC_LINK_RE = re.compile(r"\bdocs/specs/[A-Za-z0-9._/-]+\.md\b")
_PRECEDENT_HEADING_RE = re.compile(r"^##\s+Precedent\b", re.MULTILINE)
_FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_MAINTAINER_QUOTE_RE = re.compile(
    r'(?:^>\s*.*$|^.*Maintainer deferred\s*\([^)]+\)\s*:\s*"[^"\n]+".*$)',
    re.MULTILINE | re.IGNORECASE,
)

_GATE_C_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bfollow-up\s+(?:PR|issue|stack|ticket|work)\b", re.IGNORECASE),
    re.compile(r"\bfor\s+now\b", re.IGNORECASE),
    re.compile(
        r"\bdefer(?:red|ring)?\s+(?:to|until)\s+(?:a\s+)?(?:later|future|follow-up|v2|phase\s+[2-9])\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bout\s+of\s+scope\s+(?:for\s+this\s+(?:PR|change|stack)|,\s*unresolved)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bfuture\s+work\b", re.IGNORECASE),
    re.compile(r"\bstubbed\s+for\s+later\b", re.IGNORECASE),
    re.compile(r"\bleave\s+(?:for|until)\s+later\b", re.IGNORECASE),
    re.compile(r"\btackle\s+later\b", re.IGNORECASE),
    re.compile(r"\baddress(?:ed)?\s+in\s+a\s+(?:later|future|follow-up)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:slice\s+[12]|thin\s+slice|later\s+slice|minimal\s+v1|v1\s+only|good\s+enough\s+for\s+now)\b",
        re.IGNORECASE,
    ),
)

_PUBLIC_REPO_RE = re.compile(r"\be0da/tau\b", re.IGNORECASE)


@dataclass(frozen=True)
class DraftUnit:
    unit_id: int
    agent: str
    pr_numbers: tuple[int, ...] = ()


@dataclass(frozen=True)
class GateBInput:
    is_runtime_code: bool
    touches_stateful_subsystem: bool
    linked_model_paths: tuple[str, ...]
    linked_spec_paths: tuple[str, ...]
    spec_has_precedent: bool
    completeness_ok: bool
    level1_exemption_reason: str | None = None
    has_property_test: bool = False


@dataclass(frozen=True)
class GateCResult:
    matches: tuple[str, ...]
    mode: GateCMode
    blocked: bool
    warning: str | None


def evaluate_gate_a_create(
    agent: str,
    *,
    unit_id: int,
    open_draft_units: Sequence[DraftUnit],
) -> str | None:
    """Gate (a) on PR create: allow 0 draft units or joining the agent's existing draft unit."""
    agent_units = [u for u in open_draft_units if u.agent == agent]
    if not agent_units:
        return None
    if any(u.unit_id == unit_id for u in agent_units):
        return None
    existing = ", ".join(str(u.unit_id) for u in agent_units)
    return (
        f"Gate (a) refused PR create: agent {agent!r} already has an open draft PR unit "
        f"({existing}); finish or join that unit before opening unit {unit_id}."
    )


def evaluate_gate_a_ready(
    agent: str,
    *,
    unit_id: int,
    open_draft_units: Sequence[DraftUnit],
) -> str | None:
    """Gate (a) on PR ready: allow <=1 draft unit, or oldest/downstack unit when draining pileup."""
    agent_units = [u for u in open_draft_units if u.agent == agent]
    if len(agent_units) <= 1:
        return None
    oldest_unit = min(u.unit_id for u in agent_units)
    if unit_id == oldest_unit:
        return None
    return (
        f"Gate (a) refused PR ready: agent {agent!r} has multiple open draft units; "
        f"drain the oldest draft unit ({oldest_unit}) before marking unit {unit_id} ready."
    )


def extract_spine_links(body: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Extract linked docs/models/*.md and docs/specs/*.md paths from a PR body."""
    models = tuple(dict.fromkeys(_MODEL_LINK_RE.findall(body)))
    specs = tuple(dict.fromkeys(_SPEC_LINK_RE.findall(body)))
    return models, specs


def spec_has_precedent_section(spec_text: str) -> bool:
    """Return True if a spec document contains a '## Precedent' section."""
    return _PRECEDENT_HEADING_RE.search(spec_text) is not None


def is_stateful_path(path: str) -> bool:
    lowered = path.lower()
    return any(marker in lowered for marker in STATEFUL_SUBSYSTEM_MARKERS)


def _evaluate_level1_exemption(inp: GateBInput) -> list[str]:
    errors: list[str] = []
    if inp.touches_stateful_subsystem:
        errors.append(
            "Gate (b) refused: stateful subsystems cannot claim a Level-1 exemption; "
            "a Level 2 Quint model is required."
        )
    if not inp.has_property_test:
        errors.append("Gate (b) refused: Level-1 exemption requires a property test.")
    return errors


def evaluate_gate_b(inp: GateBInput) -> list[str]:
    """Gate (b): runtime-code PRs require model + spec with ## Precedent + completeness."""
    if not inp.is_runtime_code:
        return []
    if inp.level1_exemption_reason:
        return _evaluate_level1_exemption(inp)
    errors: list[str] = []
    if not inp.linked_model_paths:
        errors.append(
            "Gate (b) refused: runtime-code PR is missing a linked formal model (docs/models/...)."
        )
    if not inp.linked_spec_paths:
        errors.append(
            "Gate (b) refused: runtime-code PR is missing a linked spec (docs/specs/...)."
        )
    elif not inp.spec_has_precedent:
        errors.append("Gate (b) refused: linked spec is missing a required '## Precedent' section.")
    if not inp.completeness_ok:
        errors.append("Gate (b) refused: maturity completeness check failed.")
    return errors


def _strip_exempt_prose(text: str) -> str:
    without_fenced = _FENCED_CODE_RE.sub("", text)
    without_inline = _INLINE_CODE_RE.sub("", without_fenced)
    return _MAINTAINER_QUOTE_RE.sub("", without_inline)


def evaluate_gate_c(text: str, *, mode: GateCMode = DEFAULT_GATE_C_MODE) -> GateCResult:
    """Gate (c): anti-hedging deferral scan (advisory by default; fail-closed if enforced)."""
    prose = _strip_exempt_prose(text)
    found: list[str] = []
    for pattern in _GATE_C_PATTERNS:
        for match in pattern.finditer(prose):
            phrase = match.group(0).strip()
            if phrase and phrase not in found:
                found.append(phrase)
    if not found:
        return GateCResult(matches=(), mode=mode, blocked=False, warning=None)
    joined = ", ".join(repr(m) for m in found)
    if mode == "enforce":
        return GateCResult(
            matches=tuple(found),
            mode=mode,
            blocked=True,
            warning=f"Gate (c) refused: unquoted scope-deferring wording detected: {joined}.",
        )
    return GateCResult(
        matches=tuple(found),
        mode=mode,
        blocked=False,
        warning=f"ADVISORY Gate (c) anti-hedging match (not blocking yet): {joined}.",
    )


def evaluate_gate_d(
    *,
    kind: OutboundKind,
    target_public: bool,
    text: str,
    deny_patterns: Sequence[str],
    deny_list_error: str | None = None,
) -> str | None:
    """Gate (d): fail-closed public-repo outbound deny-list filter."""
    if not target_public:
        return None
    if deny_list_error is not None:
        return f"Gate (d) fail-closed on public outbound {kind}: {deny_list_error}"
    lowered = text.lower()
    for raw in deny_patterns:
        pattern = raw.strip()
        if not pattern or pattern.startswith("#"):
            continue
        if pattern.lower() in lowered:
            return (
                f"Gate (d) refused public outbound {kind}: "
                "content matched an overlay deny-list rule."
            )
    return None


_OUTBOUND_COMMAND_KINDS: tuple[tuple[re.Pattern[str], OutboundKind], ...] = (
    (re.compile(r"\bgh\s+issue\s+comment\b|\bgh\s+pr\s+comment\b"), "comment"),
    (re.compile(r"\bgh\s+issue\s+create\b|\btau\s+issue\s+create\b"), "issue"),
    (re.compile(r"\bgh\s+pr\s+create\b|\btau\s+pr\s+create\b"), "pr"),
    (re.compile(r"\bgit\s+commit\b"), "commit"),
    (re.compile(r"\bgit\s+push\b"), "push"),
)


def classify_outbound_command(
    command: str, *, remote_url: str | None
) -> tuple[OutboundKind, bool] | None:
    """Classify a shell command into (outbound_kind, target_public), or None if not outbound."""
    cmd = command.strip()
    if not cmd:
        return None
    public = bool(
        _PUBLIC_REPO_RE.search(cmd) or (remote_url and _PUBLIC_REPO_RE.search(remote_url))
    )
    for pattern, kind in _OUTBOUND_COMMAND_KINDS:
        if pattern.search(cmd):
            return (kind, public)
    return None
