"""Fake-port unit tests for tau.app.release (zero git or uv subprocesses)."""

from __future__ import annotations

from pathlib import Path

from tau.app import release


class FakeReleaseGit:
    def __init__(
        self,
        latest: tuple[str, str] | None = None,
        commits: list[tuple[str, str]] | None = None,
    ) -> None:
        self.latest = latest
        self.commits = commits or []
        self.last_exclude_tag: str | None = None
        self.last_since_tag: str | None = None

    def latest_package_tag(
        self, root: Path, package: str, *, exclude_tag: str | None = None
    ) -> tuple[str, str] | None:
        self.last_exclude_tag = exclude_tag
        return self.latest

    def commits_since(
        self, root: Path, since_tag: str | None, package_path: str
    ) -> list[tuple[str, str]]:
        self.last_since_tag = since_tag
        return list(self.commits)


class FakeReleaseBuild:
    def __init__(self) -> None:
        self.built_calls: list[tuple[str, str]] = []

    def load_pyproject_scripts(self, root: Path) -> tuple[str, dict[str, str]]:
        return "Demo CLI", {"tau": "tau.entrypoints.cli:main"}

    def load_template(self, name: str) -> str:
        if "resource" in name:
            return '  resource "${name}" do\n    url "${url}"\n    sha256 "${sha256}"\n  end\n'
        return (
            'class ${class_name} < Formula\n  desc "${description}"\n'
            '  homepage "${homepage}"\n  license "${license_id}"\n'
            '  url "${sdist_url}"\n  sha256 "${sdist_sha256}"\n${resources_block}end\n'
        )

    def build_python_release(
        self,
        root: Path,
        *,
        tag: str,
        out_dir: Path,
        notes_out: Path,
        repo: str = "e0da/tau",
    ) -> tuple[Path, Path]:
        self.built_calls.append((tag, repo))
        return out_dir / "tau.rb", notes_out


def test_plan_computes_next_version_and_forwards_tags(tmp_path: Path) -> None:
    git = FakeReleaseGit(
        latest=("tau/v1.2.0", "1.2.0"),
        commits=[("feat(cli): add thing", ""), ("fix(cli): bug", "")],
    )
    notes = release.plan(git, tmp_path, "tau")
    assert "1.3.0" in notes
    assert "add thing" in notes
    assert git.last_exclude_tag is None
    assert git.last_since_tag == "tau/v1.2.0"

    tagged = release.plan(git, tmp_path, "tau", for_tag="tau/v2.0.0")
    assert "2.0.0" in tagged
    assert git.last_exclude_tag == "tau/v2.0.0"


def test_formula_renders_absolute_and_relative_sdist_with_repo_and_license(tmp_path: Path) -> None:
    (tmp_path / "py").mkdir()
    (tmp_path / "py" / "uv.lock").write_text('version = 1\n[[package]]\nname = "tau"\n', "utf-8")
    rel_sdist = tmp_path / "dist" / "tau-0.1.0.tar.gz"
    rel_sdist.parent.mkdir()
    rel_sdist.write_bytes(b"fake-tarball")

    # Relative sdist path + custom repo
    rendered_rel = release.formula(
        FakeReleaseBuild(),
        tmp_path,
        "tau",
        tag="tau/v0.1.0",
        sdist="dist/tau-0.1.0.tar.gz",
        repo="org/custom",
    )
    assert 'desc "Demo CLI"' in rendered_rel
    assert 'homepage "https://github.com/org/custom"' in rendered_rel
    assert 'license "MIT"' in rendered_rel
    assert (
        'url "https://github.com/org/custom/releases/download/tau/v0.1.0/tau-0.1.0.tar.gz"'
        in rendered_rel
    )

    # Absolute sdist path outside root
    other = tmp_path / "abs.tar.gz"
    other.write_bytes(b"other-tarball")
    rendered_abs = release.formula(
        FakeReleaseBuild(), tmp_path, "tau", tag="tau/v0.2.0", sdist=str(other)
    )
    assert "/releases/download/tau/v0.2.0/abs.tar.gz" in rendered_abs


def test_build_delegates_tag_and_repo_to_builder_port(tmp_path: Path) -> None:
    builder = FakeReleaseBuild()
    f_path, n_path = release.build(
        builder,
        tmp_path,
        tag="tau/v0.1.0",
        out_dir=tmp_path / "dist",
        notes_out=tmp_path / "notes.md",
        repo="org/custom",
    )
    assert builder.built_calls == [("tau/v0.1.0", "org/custom")]
    assert f_path == tmp_path / "dist" / "tau.rb"
    assert n_path == tmp_path / "notes.md"
