"""`repo.git_hook.run`: run one git hook command, keeping its output when it fails."""

from __future__ import annotations

from collections.abc import Sequence

from tau.adapters.git_hook import GitSite, SubprocessCommand
from tau.contracts.git_hook import CommandPort, GitHookRun, SitePort
from tau.domain.git_hook import log_name, trailer


def run(
    name: str,
    argv: Sequence[str],
    *,
    command: CommandPort | None = None,
    site: SitePort | None = None,
) -> GitHookRun:
    """Run `argv` as the git hook command `name`.

    A failure keeps the output under `<git common dir>/hook-logs/`, because a caller that
    discards a hook's output would otherwise leave the failure undiagnosable.
    """
    result = (command or SubprocessCommand()).run(argv)
    if result.status == 0:
        return GitHookRun(status=0, kept=None)
    sites = site or GitSite()
    where = sites.site()
    path = where.log_dir / log_name(name, where.at)
    sites.keep(path, result.output + trailer(result.status, where, output=result.output))
    return GitHookRun(status=result.status, kept=path)
