"""Pure generic safety checks for agent harness hooks (agent-repo, hooks-on, mise-shims)."""

from __future__ import annotations

import posixpath
import re
import shlex
from collections.abc import Sequence
from pathlib import Path

_GT_WRITE_SUBCOMMANDS = frozenset({"create", "c", "modify", "m", "ss", "submit", "s"})
_CONTROL_CHARS = frozenset("();|&\n")
_COMMAND_WRAPPERS = frozenset({"env", "command", "exec", "nohup", "time"})
_SHELL_NAMES = frozenset({"sh", "bash", "zsh"})
_ENV_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


def _normalize_path(base: Path, raw_target: str, *, home: Path | None = None) -> Path:
    expanded = raw_target
    if home is not None and (expanded == "~" or expanded.startswith("~/")):
        expanded = f"{home}{expanded[1:]}"
    joined = expanded if expanded.startswith("/") else f"{base}/{expanded}"
    return Path(posixpath.normpath(joined))


def _tokenize_shell(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars="();<>|&\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        return command.split()


def _unwrap_program(words: list[str]) -> list[str]:
    idx = 0
    while idx < len(words) and (
        _ENV_ASSIGNMENT.match(words[idx]) or words[idx] in _COMMAND_WRAPPERS
    ):
        idx += 1
    rest = words[idx:]
    if rest and Path(rest[0]).name in _SHELL_NAMES and len(rest) > 1:
        return rest[1:]
    return rest


def _git_write_target(words: list[str], cwd: Path, *, home: Path | None) -> Path | None:
    target = cwd
    idx = 1
    while idx < len(words) and words[idx].startswith("-"):
        takes_value = words[idx] in {"-C", "-c"} and idx + 1 < len(words)
        if takes_value and words[idx] == "-C":
            target = _normalize_path(target, words[idx + 1], home=home)
        idx += 2 if takes_value else 1
    sub = words[idx:]
    is_write = sub[:1] == ["commit"] or sub[:2] == ["worktree", "add"]
    return target if is_write else None


def _command_write_target(words: list[str], cwd: Path, *, home: Path | None) -> Path | None:
    unwrapped = _unwrap_program(words)
    if not unwrapped:
        return None
    name = Path(unwrapped[0]).name
    if name == "gt":
        sub = [word for word in unwrapped[1:] if not word.startswith("-")]
        return cwd if sub and sub[0] in _GT_WRITE_SUBCOMMANDS else None
    if name == "git":
        return _git_write_target(unwrapped, cwd, home=home)
    return None


def _split_commands_with_cwd(
    command: str,
    cwd: Path,
    *,
    home: Path | None,
) -> list[tuple[list[str], Path]]:
    found: list[tuple[list[str], Path]] = []
    outer_stack: list[Path] = []
    words: list[str] = []
    current = cwd
    for token in [*_tokenize_shell(command), "\n"]:
        if not (token and set(token) <= _CONTROL_CHARS):
            words.append(token)
            continue
        if words[:1] == ["cd"] and len(words) > 1:
            current = _normalize_path(current, words[1], home=home)
        elif words:
            found.append((words, current))
        words = []
        current = _apply_subshell_parens(token, current, outer_stack)
    return found


def _apply_subshell_parens(token: str, current: Path, stack: list[Path]) -> Path:
    for char in token:
        if char == "(":
            stack.append(current)
        elif char == ")" and stack:
            current = stack.pop()
    return current


def extract_write_targets(
    command: str,
    cwd: Path,
    *,
    home: Path | None = None,
) -> tuple[tuple[tuple[str, ...], Path], ...]:
    """Return `(command_words, target_dir)` for each repository write in a shell command."""
    targets: list[tuple[tuple[str, ...], Path]] = []
    for words, where in _split_commands_with_cwd(command, cwd, home=home):
        target = _command_write_target(words, where, home=home)
        if target is not None:
            targets.append((tuple(words), target))
    return tuple(targets)


def evaluate_agent_repo_writes(
    targets: Sequence[tuple[tuple[str, ...], Path | None]],
    *,
    agents_root: Path,
) -> str | None:
    """Refuse repository writes targeting a git common directory outside `agents_root`."""
    refusals = [
        f"agent-repo: `{shlex.join(words)}` writes in {common}, outside {agents_root}."
        for words, common in targets
        if common is not None and agents_root != common and agents_root not in common.parents
    ]
    if not refusals:
        return None
    advice = (
        f"Agents work only in checkouts under {agents_root}, "
        "never in canonical maintainer checkouts."
    )
    return "\n".join((*refusals, advice))


def evaluate_hooks_on(
    *,
    repo_root: Path | None,
    has_githooks_dir: bool,
    hooks_path: str | None,
    has_lefthook_config: bool,
    git_hooks_dir_has_lefthook: bool,
) -> str | None:
    """Verify git hooks or lefthook shims are active when configured in the repository."""
    if repo_root is None:
        return None
    if has_githooks_dir:
        configured = (hooks_path or "").strip()
        valid = {".githooks", str(repo_root / ".githooks")}
        return (
            None
            if configured in valid
            else (
                f"hooks-on: git hooks are off in {repo_root} (core.hooksPath={configured!r}); "
                "run `mise run setup` before committing."
            )
        )
    if has_lefthook_config and not git_hooks_dir_has_lefthook:
        return (
            f"hooks-on: lefthook git hooks are not installed in {repo_root}; "
            "run `lefthook install` (or `mise run setup`) before committing."
        )
    return None


def evaluate_mise_shims(
    *,
    path_value: str,
    shims_dir: Path,
    shims_dir_exists: bool,
) -> str | None:
    """Verify that the mise shims directory exists and is present on PATH."""
    if not shims_dir_exists:
        return (
            f"mise-shims: mise shims directory does not exist at {shims_dir}; "
            "install mise or run `mise reshim`."
        )
    expected = str(shims_dir).rstrip("/")
    entries = {entry.rstrip("/") for entry in path_value.split(":") if entry}
    if expected in entries:
        return None
    return (
        f"mise-shims: {shims_dir} is not on PATH; "
        f'add `export PATH="{shims_dir}:$PATH"` for non-interactive agent shells.'
    )
