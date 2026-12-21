"""Pure PreToolUse gate rules for tau-family (`e0da`) repositories."""

from __future__ import annotations

import re
import shlex

TAU_FAMILY_OWNER = "e0da"
PROTECTED_BRANCH = "main"
_MIN_GH_PR_ARGS = 3
_MIN_OWNER_REPO_PARTS = 2
_SHORT_REPO_PREFIX_LEN = 2
_REMOTE_OWNER_RE = re.compile(
    r"^(?:(?:ssh|https?)://(?:[^/@]+@)?[^/:]+(?::\d+)?/|[^@/:]+@[^/:]+:)(?P<owner>[^/]+)/[^/]+$"
)
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")
_SEGMENT_SEPS = frozenset({"&&", "||", ";", "|", "&", "\n"})
_GIT_OPTS_WITH_ARG = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})
_PUSH_OPTS_WITH_ARG = frozenset({"--repo", "--receive-pack", "--exec", "-o", "--push-option"})


def parse_remote_owner(url: str | None) -> str | None:
    """Extract the repository owner from a GitHub-style git remote URL, or None."""
    if not url:
        return None
    match = _REMOTE_OWNER_RE.match(url.strip())
    return match.group("owner").lower() if match is not None else None


def _is_tau_family_owner(owner: str | None) -> bool:
    return owner is not None and owner.lower() == TAU_FAMILY_OWNER


def _strip_env_prefix(tokens: tuple[str, ...]) -> tuple[str, ...]:
    idx = 0
    while idx < len(tokens) and _ENV_ASSIGN_RE.match(tokens[idx]):
        idx += 1
    return tokens[idx:]


def split_shell_commands(command: str) -> tuple[tuple[str, ...], ...]:
    """Split a shell command string into individual command argv tuples."""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|")
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return ()
    segments: list[tuple[str, ...]] = []
    current: list[str] = []
    for token in tokens:
        if token in _SEGMENT_SEPS or all(ch in ";|&\n" for ch in token):
            if current:
                segments.append(tuple(current))
                current = []
            continue
        current.append(token)
    if current:
        segments.append(tuple(current))
    return tuple(stripped for seg in segments if (stripped := _strip_env_prefix(seg)))


def _owner_from_repo_arg(value: str) -> str | None:
    parts = value.strip().split("/")
    if len(parts) >= _MIN_OWNER_REPO_PARTS and parts[-2]:
        return parts[-2].lower()
    return None


def _explicit_gh_repo_owner(args: tuple[str, ...]) -> str | None:
    for idx, arg in enumerate(args):
        if arg in ("-R", "--repo") and idx + 1 < len(args):
            return _owner_from_repo_arg(args[idx + 1])
        if arg.startswith("--repo="):
            return _owner_from_repo_arg(arg.removeprefix("--repo="))
        if arg.startswith("-R") and len(arg) > _SHORT_REPO_PREFIX_LEN:
            return _owner_from_repo_arg(arg[_SHORT_REPO_PREFIX_LEN:])
    return None


_TRUTHY_DRAFT_VALUES = frozenset({"true", "1", "yes"})


def _has_draft_flag(args: tuple[str, ...]) -> bool:
    draft = False
    for arg in args:
        if arg == "--":
            break
        if arg in ("--draft", "-d"):
            draft = True
        elif arg.startswith("--draft="):
            draft = arg.removeprefix("--draft=").strip().lower() in _TRUTHY_DRAFT_VALUES
        elif arg.startswith("-d="):
            draft = arg.removeprefix("-d=").strip().lower() in _TRUTHY_DRAFT_VALUES
    return draft


def _gh_pr_reason(args: tuple[str, ...], *, remote_owner: str | None) -> str | None:
    if len(args) < _MIN_GH_PR_ARGS or args[0] != "gh" or args[1] != "pr":
        return None
    subcmd = args[2]
    explicit_owner = _explicit_gh_repo_owner(args[3:])
    effective_owner = explicit_owner if explicit_owner is not None else remote_owner
    if subcmd not in ("ready", "create") or not _is_tau_family_owner(effective_owner):
        return None
    if subcmd == "ready":
        return (
            "Direct `gh pr ready` is refused in e0da repos; "
            "use `tau pr ready <pr>` so approval, green CI, PR body, and mergeability are verified."
        )
    return (
        None
        if _has_draft_flag(args[3:])
        else "`gh pr create` without `--draft` is refused in e0da repos; "
        "open as a draft (`--draft`) and use `tau pr ready <pr>` to mark it ready."
    )


def _git_push_positionals(args: tuple[str, ...]) -> tuple[str, ...] | None:
    """Return positional arguments after `git [global-opts] push [push-opts]`, or None."""
    if not args or args[0] != "git":
        return None
    idx = 1
    while idx < len(args) and args[idx].startswith("-"):
        opt = args[idx]
        idx += 2 if opt in _GIT_OPTS_WITH_ARG else 1
    if idx >= len(args) or args[idx] != "push":
        return None
    idx += 1
    positionals: list[str] = []
    while idx < len(args):
        arg = args[idx]
        if arg == "--":
            positionals.extend(args[idx + 1 :])
            break
        if arg in _PUSH_OPTS_WITH_ARG:
            idx += 2
            continue
        if arg.startswith("-"):
            idx += 1
            continue
        positionals.append(arg)
        idx += 1
    return tuple(positionals)


def _refspec_targets_main(refspec: str) -> bool:
    dest = refspec.split(":", 1)[1] if ":" in refspec else refspec
    cleaned = dest.lstrip("+")
    return cleaned in (PROTECTED_BRANCH, f"refs/heads/{PROTECTED_BRANCH}")


def _git_push_reason(
    args: tuple[str, ...],
    *,
    remote_owner: str | None,
    current_branch: str | None,
) -> str | None:
    positionals = _git_push_positionals(args)
    if positionals is None or not _is_tau_family_owner(remote_owner):
        return None
    refspecs = positionals[1:]
    targets_main = (
        any(_refspec_targets_main(spec) for spec in refspecs)
        if refspecs
        else current_branch == PROTECTED_BRANCH
    )
    if targets_main:
        return (
            "Direct `git push` targeting `main` is refused in e0da repos; "
            "push a feature branch and open a draft PR instead."
        )
    return None


def evaluate_ready_gate(
    tool_name: str,
    command: str,
    *,
    remote_url: str | None,
) -> str | None:
    """Return a refusal reason for ready-gate violations, or None when allowed."""
    if tool_name != "Bash" or not command.strip():
        return None
    remote_owner = parse_remote_owner(remote_url)
    for segment in split_shell_commands(command):
        if (reason := _gh_pr_reason(segment, remote_owner=remote_owner)) is not None:
            return reason
    return None


def evaluate_main_push_gate(
    tool_name: str,
    command: str,
    *,
    remote_url: str | None,
    current_branch: str | None,
) -> str | None:
    """Return a refusal reason for main-push-gate violations, or None when allowed."""
    if tool_name != "Bash" or not command.strip():
        return None
    remote_owner = parse_remote_owner(remote_url)
    for segment in split_shell_commands(command):
        reason = _git_push_reason(
            segment,
            remote_owner=remote_owner,
            current_branch=current_branch,
        )
        if reason is not None:
            return reason
    return None
