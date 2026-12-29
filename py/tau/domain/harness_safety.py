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
_GIT_VALUE_FLAGS = frozenset({"-c", "--work-tree", "--namespace", "--config-env", "--super-prefix"})
_ENV_IGNORE_FLAGS = frozenset({"-i", "-", "--ignore-environment"})
_ENV_SIMPLE_FLAGS = frozenset({"-0", "--null", "-v", "--debug"})
_MAX_SHELL_DEPTH = 8


def _normalize_path(base: Path, raw_target: str, *, home: Path | None = None) -> Path:
    expanded = raw_target
    if home is not None and (expanded == "~" or expanded.startswith("~/")):
        expanded = f"{home}{expanded[1:]}"
    joined = expanded if expanded.startswith("/") else f"{base}/{expanded}"
    return Path(posixpath.normpath(joined))


def _git_dir_to_target(base: Path, raw_git_dir: str, *, home: Path | None) -> Path:
    resolved = _normalize_path(base, raw_git_dir, home=home)
    return resolved.parent if resolved.name == ".git" else resolved


def _flag_value(
    words: list[str],
    idx: int,
    *,
    short: str = "",
    long_opt: str = "",
) -> tuple[str | None, int]:
    word = words[idx]
    if word in {short, long_opt} and word and idx + 1 < len(words):
        return words[idx + 1], 2
    if short and word.startswith(short) and word != short:
        return word.removeprefix(short), 1
    prefix = f"{long_opt}="
    if long_opt and word.startswith(prefix):
        return word.removeprefix(prefix), 1
    return None, 0


def _tokenize_shell(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars="();<>|&\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        return command.split()


def _step_env_flag(
    words: list[str],
    idx: int,
    cwd: Path,
    git_dir: str | None,
    *,
    home: Path | None,
) -> tuple[int, Path, str | None, bool]:
    word = words[idx]
    unset_val, unset_step = _flag_value(words, idx, short="-u", long_opt="--unset")
    chdir_val, chdir_step = _flag_value(words, idx, short="-C", long_opt="--chdir")
    _, split_step = _flag_value(words, idx, short="-S", long_opt="--split-string")
    if word == "--":
        result = (idx + 1, cwd, git_dir, False)
    elif word in _ENV_IGNORE_FLAGS:
        result = (idx + 1, cwd, None, True)
    elif word in _ENV_SIMPLE_FLAGS:
        result = (idx + 1, cwd, git_dir, True)
    elif unset_step:
        result = (idx + unset_step, cwd, (None if unset_val == "GIT_DIR" else git_dir), True)
    elif chdir_step and chdir_val is not None:
        result = (idx + chdir_step, _normalize_path(cwd, chdir_val, home=home), git_dir, True)
    elif split_step:
        result = (idx + split_step, cwd, git_dir, True)
    elif _ENV_ASSIGNMENT.match(word):
        next_git = word.removeprefix("GIT_DIR=") or None if word.startswith("GIT_DIR=") else git_dir
        result = (idx + 1, cwd, next_git, True)
    else:
        result = (idx, cwd, git_dir, False)
    return result


def _consume_env_flags(
    words: list[str],
    idx: int,
    cwd: Path,
    git_dir: str | None,
    *,
    home: Path | None,
) -> tuple[int, Path, str | None]:
    while idx < len(words):
        idx, cwd, git_dir, keep_going = _step_env_flag(words, idx, cwd, git_dir, home=home)
        if not keep_going:
            break
    return idx, cwd, git_dir


def _unwrap_program(
    words: list[str],
    cwd: Path,
    *,
    home: Path | None,
    git_dir: str | None = None,
) -> tuple[list[str], Path, str | None]:
    idx = 0
    while idx < len(words):
        word = words[idx]
        if _ENV_ASSIGNMENT.match(word):
            if word.startswith("GIT_DIR="):
                git_dir = word.removeprefix("GIT_DIR=") or None
            idx += 1
            continue
        name = Path(word).name
        if name == "env":
            idx, cwd, git_dir = _consume_env_flags(words, idx + 1, cwd, git_dir, home=home)
            continue
        if name in _COMMAND_WRAPPERS:
            idx += 1
            continue
        break
    return words[idx:], cwd, git_dir


def _extract_shell_c_script(words: list[str]) -> str | None:
    if not words or Path(words[0]).name not in _SHELL_NAMES:
        return None
    has_c = False
    idx = 1
    while idx < len(words):
        word = words[idx]
        if word == "--":
            idx += 1
            break
        if word in {"-o", "+o"}:
            idx += 2
            continue
        if word.startswith("-") and word != "-":
            if not word.startswith("--") and "c" in word[1:]:
                has_c = True
            idx += 1
            continue
        break
    return words[idx] if has_c and idx < len(words) else None


def _git_write_target(
    words: list[str],
    cwd: Path,
    *,
    home: Path | None,
    env_git_dir: str | None = None,
) -> Path | None:
    target = cwd
    explicit_git_dir: Path | None = None
    idx = 1
    while idx < len(words) and words[idx].startswith("-"):
        c_val, c_step = _flag_value(words, idx, short="-C")
        gd_val, gd_step = _flag_value(words, idx, long_opt="--git-dir")
        if c_step and c_val is not None:
            target = _normalize_path(target, c_val, home=home)
            idx += c_step
        elif gd_step and gd_val is not None:
            explicit_git_dir = _git_dir_to_target(target, gd_val, home=home)
            idx += gd_step
        elif words[idx] in _GIT_VALUE_FLAGS and idx + 1 < len(words):
            idx += 2
        else:
            idx += 1
    sub = words[idx:]
    if sub[:1] != ["commit"] and sub[:2] != ["worktree", "add"]:
        return None
    if explicit_git_dir is not None:
        return explicit_git_dir
    if env_git_dir is not None:
        return _git_dir_to_target(target, env_git_dir, home=home)
    return target


def _command_write_targets(
    words: list[str],
    cwd: Path,
    *,
    home: Path | None,
    env_git_dir: str | None = None,
    depth: int = 0,
) -> list[tuple[tuple[str, ...], Path]]:
    unwrapped, effective_cwd, git_dir = _unwrap_program(words, cwd, home=home, git_dir=env_git_dir)
    if not unwrapped:
        return []
    script = _extract_shell_c_script(unwrapped)
    if script is not None and depth < _MAX_SHELL_DEPTH:
        return list(
            _extract_write_targets(
                script,
                effective_cwd,
                home=home,
                env_git_dir=git_dir,
                depth=depth + 1,
            )
        )
    name = Path(unwrapped[0]).name
    target: Path | None = None
    if name == "gt":
        sub = [word for word in unwrapped[1:] if not word.startswith("-")]
        target = effective_cwd if sub and sub[0] in _GT_WRITE_SUBCOMMANDS else None
    elif name == "git":
        target = _git_write_target(unwrapped, effective_cwd, home=home, env_git_dir=git_dir)
    return [(tuple(words), target)] if target is not None else []


def _cd_target(words: list[str], current: Path, *, home: Path | None) -> Path:
    idx = 1
    while idx < len(words):
        word = words[idx]
        if word == "--":
            idx += 1
            break
        if word == "-":
            return current
        if word.startswith("-"):
            idx += 1
            continue
        break
    if idx < len(words):
        return _normalize_path(current, words[idx], home=home)
    return home if home is not None else current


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
        if words[:1] == ["cd"]:
            current = _cd_target(words, current, home=home)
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


def _extract_write_targets(
    command: str,
    cwd: Path,
    *,
    home: Path | None = None,
    env_git_dir: str | None = None,
    depth: int = 0,
) -> tuple[tuple[tuple[str, ...], Path], ...]:
    targets: list[tuple[tuple[str, ...], Path]] = []
    for words, where in _split_commands_with_cwd(command, cwd, home=home):
        targets.extend(
            _command_write_targets(
                words,
                where,
                home=home,
                env_git_dir=env_git_dir,
                depth=depth,
            )
        )
    return tuple(targets)


def extract_write_targets(
    command: str,
    cwd: Path,
    *,
    home: Path | None = None,
) -> tuple[tuple[tuple[str, ...], Path], ...]:
    """Return `(command_words, target_dir)` for each repository write in a shell command."""
    return _extract_write_targets(command, cwd, home=home)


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
        normalized = posixpath.normpath(configured) if configured else ""
        valid = {".githooks", posixpath.normpath(str(repo_root / ".githooks"))}
        return (
            None
            if normalized in valid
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
