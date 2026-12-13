"""Structural check: enforce plain POSIX sh over bash for any shell scripts (#444)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BASH_SHEBANG_RE = re.compile(r"^#!\s*/\S*bash\b|^#!\s*/usr/bin/env\s+(?:-\S+\s+)*bash\b")


def _first_line(path: Path) -> str | None:
    try:
        with path.open("rb") as fh:
            raw = fh.readline(256)
    except OSError:
        return None
    if b"\x00" in raw:
        return None
    return raw.decode("utf-8", errors="ignore").strip()


def check_shell_scripts(root: Path, files: list[Path]) -> list[str]:
    """Return policy violations for tracked files under `root`."""
    violations: list[str] = []
    for path in files:
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        first = _first_line(path)
        if first is None:
            continue
        if _BASH_SHEBANG_RE.match(first):
            violations.append(f"{rel}: uses bash shebang ({first!r}); use plain POSIX #!/bin/sh")
            continue
        if path.suffix == ".sh":
            if first != "#!/bin/sh":
                violations.append(f"{rel}: .sh script must start with #!/bin/sh (got {first!r})")
                continue
            proc = subprocess.run(
                ["sh", "-n", str(path)],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            if proc.returncode != 0:
                violations.append(f"{rel}: failed sh -n: {proc.stderr.strip()}")
    return violations


def test_repo_forbids_bash_shebangs_and_validates_posix_sh() -> None:
    ls = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=_REPO_ROOT,
        capture_output=True,
        check=True,
        timeout=10,
    )
    tracked = [_REPO_ROOT / name.decode("utf-8") for name in ls.stdout.split(b"\x00") if name]
    assert check_shell_scripts(_REPO_ROOT, tracked) == []


def test_check_shell_scripts_catches_bash_and_invalid_posix_sh(tmp_path: Path) -> None:
    bash_script = tmp_path / "bad_bash"
    bash_script.write_text("#!/usr/bin/env bash\necho hi\n", encoding="utf-8")

    no_shebang = tmp_path / "missing.sh"
    no_shebang.write_text("echo hi\n", encoding="utf-8")

    bad_syntax = tmp_path / "broken.sh"
    bad_syntax.write_text("#!/bin/sh\nif true; then\n", encoding="utf-8")

    good_sh = tmp_path / "good.sh"
    good_sh.write_text("#!/bin/sh\nset -eu\necho ok\n", encoding="utf-8")

    violations = check_shell_scripts(tmp_path, [bash_script, no_shebang, bad_syntax, good_sh])
    assert len(violations) == 3
    assert any("bad_bash" in v and "bash shebang" in v for v in violations)
    assert any("missing.sh" in v and "#!/bin/sh" in v for v in violations)
    assert any("broken.sh" in v and "sh -n" in v for v in violations)
