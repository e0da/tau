"""Package-resource loader for standalone template files in tau-gov."""

from __future__ import annotations

from importlib import resources


def load_template(name: str) -> str:
    """Read a standalone UTF-8 template file packaged under tau_gov.templates."""
    return resources.files("tau_gov.templates").joinpath(name).read_text(encoding="utf-8")
