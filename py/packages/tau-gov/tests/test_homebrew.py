"""Tests for Homebrew Python formula generation in tau-gov."""

from __future__ import annotations

import pytest
from tau_gov.adapters.templates import load_template
from tau_gov.domain.homebrew import (
    FormulaSpec,
    collect_lock_resources,
    render_python_formula,
)


def test_collect_lock_resources_and_render_formula() -> None:
    lock_data: dict[str, object] = {
        "package": [
            {
                "name": "chatgpt-export",
                "dependencies": [{"name": "httpx"}, {"name": "websockets"}],
            },
            {
                "name": "httpx",
                "dependencies": [{"name": "idna"}],
                "sdist": {
                    "url": "https://files.pythonhosted.org/httpx-0.29.0.tar.gz",
                    "hash": "sha256:" + "a" * 64,
                },
            },
            {
                "name": "idna",
                "sdist": {
                    "url": "https://files.pythonhosted.org/idna-3.21.tar.gz",
                    "hash": "sha256:" + "b" * 64,
                },
            },
            {
                "name": "websockets",
                "sdist": {
                    "url": "https://files.pythonhosted.org/websockets-17.4.tar.gz",
                    "hash": "sha256:" + "c" * 64,
                },
            },
        ]
    }
    resources = collect_lock_resources(lock_data, "chatgpt-export")
    assert [r.name for r in resources] == ["httpx", "idna", "websockets"]

    rb = render_python_formula(
        FormulaSpec(
            package="chatgpt-export",
            description="Loss-aware ChatGPT exporter",
            homepage="https://github.com/e0da/tau",
            license_id="MIT",
            sdist_url="https://github.com/e0da/tau/releases/download/chatgpt-export/v0.1.0/chatgpt_export-0.1.0.tar.gz",
            sdist_sha256="d" * 64,
        ),
        resources,
        formula_template=load_template("homebrew_formula.rb.tmpl"),
        resource_template=load_template("homebrew_resource.rb.tmpl"),
    )
    assert "class ChatgptExport < Formula" in rb
    assert "include Language::Python::Virtualenv" in rb
    assert 'resource "websockets" do' in rb
    assert 'sha256 "' + "c" * 64 + '"' in rb
    assert 'shell_output("#{bin}/chatgpt-export --version")' in rb


def test_collect_lock_resources_validation_errors() -> None:
    with pytest.raises(ValueError, match="missing 'package'"):
        collect_lock_resources({}, "chatgpt-export")
    with pytest.raises(ValueError, match="not found"):
        collect_lock_resources({"package": []}, "chatgpt-export")
    with pytest.raises(ValueError, match="no sdist"):
        collect_lock_resources(
            {
                "package": [
                    {"name": "chatgpt-export", "dependencies": [{"name": "dep"}]},
                    {"name": "dep"},
                ]
            },
            "chatgpt-export",
        )
    with pytest.raises(ValueError, match="missing url or hash"):
        collect_lock_resources(
            {
                "package": [
                    {"name": "chatgpt-export", "dependencies": [{"name": "dep"}]},
                    {"name": "dep", "sdist": {"url": "https://example.com/a.tar.gz"}},
                ]
            },
            "chatgpt-export",
        )
