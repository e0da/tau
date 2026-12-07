"""Pure Homebrew Python formula generator from uv.lock and release sdist metadata."""

from __future__ import annotations

from dataclasses import dataclass
from string import Template
from typing import cast


@dataclass(frozen=True, slots=True)
class FormulaResource:
    """A pinned PyPI sdist resource block for a Homebrew Python formula."""

    name: str
    url: str
    sha256: str


@dataclass(frozen=True, slots=True)
class FormulaSpec:
    """Inputs required to render a Homebrew Python CLI formula."""

    package: str
    description: str
    homepage: str
    license_id: str
    sdist_url: str
    sdist_sha256: str


def _class_name(package: str) -> str:
    return "".join(part.capitalize() for part in package.split("-") if part)


def _index_lock_packages(lock_data: dict[str, object]) -> dict[str, dict[str, object]]:
    raw_pkgs = lock_data.get("package")
    if not isinstance(raw_pkgs, list):
        raise ValueError("uv.lock is missing 'package' list.")
    indexed: dict[str, dict[str, object]] = {}
    for item in cast(list[object], raw_pkgs):
        if isinstance(item, dict):
            pkg = cast(dict[str, object], item)
            name = pkg.get("name")
            if isinstance(name, str):
                indexed[name] = pkg
    return indexed


def _extract_resource(name: str, pkg: dict[str, object]) -> FormulaResource:
    sdist = pkg.get("sdist")
    if not isinstance(sdist, dict):
        raise ValueError(f"Dependency {name!r} in uv.lock has no sdist entry.")
    sdist_dict = cast(dict[str, object], sdist)
    url = sdist_dict.get("url")
    raw_hash = sdist_dict.get("hash")
    if not isinstance(url, str) or not isinstance(raw_hash, str):
        raise ValueError(f"Dependency {name!r} sdist is missing url or hash.")
    sha256 = raw_hash.removeprefix("sha256:")
    return FormulaResource(name=name, url=url, sha256=sha256)


def collect_lock_resources(
    lock_data: dict[str, object],
    root_package: str,
) -> tuple[FormulaResource, ...]:
    """Walk transitive runtime dependencies of root_package in uv.lock."""
    indexed = _index_lock_packages(lock_data)
    if root_package not in indexed:
        raise ValueError(f"Package {root_package!r} not found in uv.lock.")

    visited: set[str] = set()
    queue: list[str] = [root_package]
    resources: list[FormulaResource] = []
    while queue:
        current = queue.pop(0)
        deps = indexed[current].get("dependencies")
        if not isinstance(deps, list):
            continue
        for raw_dep in cast(list[object], deps):
            if not isinstance(raw_dep, dict):
                continue
            dep_name = cast(dict[str, object], raw_dep).get("name")
            if isinstance(dep_name, str) and dep_name not in visited and dep_name in indexed:
                visited.add(dep_name)
                resources.append(_extract_resource(dep_name, indexed[dep_name]))
                queue.append(dep_name)
    resources.sort(key=lambda r: r.name)
    return tuple(resources)


_RESOURCE_TEMPLATE = Template(
    '  resource "$name" do\n    url "$url"\n    sha256 "$sha256"\n  end\n'
)

_FORMULA_TEMPLATE = Template(
    """class $class_name < Formula
  include Language::Python::Virtualenv

  desc "$description"
  homepage "$homepage"
  url "$sdist_url"
  sha256 "$sdist_sha256"
  license "$license_id"

  depends_on "python@3.12"
$resources_block
  def install
    virtualenv_install_with_resources
  end

  test do
    assert_match "$package", shell_output("#{bin}/$package --version")
  end
end
"""
)


def render_python_formula(
    spec: FormulaSpec,
    resources: tuple[FormulaResource, ...],
) -> str:
    """Render a deterministic Homebrew Formula (.rb) for a Python CLI package."""
    rendered_resources = "\n".join(
        _RESOURCE_TEMPLATE.substitute(name=res.name, url=res.url, sha256=res.sha256)
        for res in resources
    )
    resources_block = f"\n{rendered_resources}" if rendered_resources else ""
    return _FORMULA_TEMPLATE.substitute(
        class_name=_class_name(spec.package),
        description=spec.description.replace('"', '\\"'),
        homepage=spec.homepage,
        sdist_url=spec.sdist_url,
        sdist_sha256=spec.sdist_sha256,
        license_id=spec.license_id,
        resources_block=resources_block,
        package=spec.package,
    )
