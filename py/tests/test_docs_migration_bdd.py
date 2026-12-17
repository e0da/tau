"""BDD and integration tests for docs migration and the no-prose-docs check."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import cast

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau.adapters.gh_docs import GhDocsIssueStore
from tau.app.docs import migration, prose
from tau.contracts.docs_migration import (
    CreatedIssue,
    CreateIssueSpec,
    ExistingIssue,
    RepoMetadata,
    UpdateIssueSpec,
)
from tau.domain.docs_migration import MigrationInventory, build_inventory, is_valid_pointer

scenarios("../../docs/specs/docs-migration.feature")


class _FakeIssueStore:
    def __init__(self) -> None:
        self.issues: dict[int, ExistingIssue] = {}
        self._next_num = 100
        self.create_calls = 0
        self.update_calls = 0

    def repo_metadata(self, repo: str) -> RepoMetadata:
        return RepoMetadata(
            repo_id=f"R_{repo}",
            label_ids={"documentation": "L_doc", "adr": "L_adr"},
        )

    def list_existing_issues(self, repo: str) -> tuple[ExistingIssue, ...]:
        return tuple(self.issues.values())

    def create_issues_batch(
        self,
        repo_id: str,
        specs: Sequence[CreateIssueSpec],
    ) -> tuple[CreatedIssue, ...]:
        self.create_calls += 1
        created: list[CreatedIssue] = []
        for spec in specs:
            num = self._next_num
            self._next_num += 1
            node_id = f"I_{num}"
            self.issues[num] = ExistingIssue(
                number=num, node_id=node_id, title=spec.title, body=spec.body
            )
            created.append(CreatedIssue(number=num, node_id=node_id))
        return tuple(created)

    def update_issues_batch(self, updates: Sequence[UpdateIssueSpec]) -> None:
        self.update_calls += 1
        by_node = {i.node_id: i for i in self.issues.values()}
        for upd in updates:
            old = by_node[upd.node_id]
            self.issues[old.number] = ExistingIssue(
                number=old.number, node_id=old.node_id, title=old.title, body=upd.body
            )


def _clean_git_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _init_git_repo(root: Path, files: dict[str, str]) -> None:
    env = _clean_git_env()
    subprocess.run(["git", "init", "-q", str(root)], env=env, check=True)
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content.replace("\\n", "\n"), encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "."], env=env, check=True)


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key, raising=False)
    return {"root": tmp_path, "store": _FakeIssueStore()}


@given("a repository containing:")
def given_repo(ctx: dict[str, object], datatable: list[list[str]]) -> None:
    root = cast(Path, ctx["root"])
    files = {row[0]: row[1] for row in datatable[1:]}
    _init_git_repo(root, files)
    ctx["files"] = [(k, v.replace("\\n", "\n")) for k, v in files.items()]


@when("I build the docs migration inventory")
def when_build_inventory(ctx: dict[str, object]) -> None:
    files = cast(list[tuple[str, str]], ctx["files"])
    ctx["inventory"] = build_inventory(files)


@then(parsers.parse('"{path}" is classified as "{classification}"'))
def then_classified(ctx: dict[str, object], path: str, classification: str) -> None:
    inv = cast(MigrationInventory, ctx["inventory"])
    by_path = {e.path: e for e in inv.entries}
    assert by_path[path].classification == classification


@then(parsers.parse('"{path}" is classified as "{classification}" with kind "{kind}"'))
def then_classified_with_kind(
    ctx: dict[str, object], path: str, classification: str, kind: str
) -> None:
    inv = cast(MigrationInventory, ctx["inventory"])
    by_path = {e.path: e for e in inv.entries}
    assert by_path[path].classification == classification
    assert by_path[path].issue_kind == kind


@when("I run docs migration in live mode")
@when("I run docs migration in live mode again")
def when_run_live(ctx: dict[str, object]) -> None:
    root = cast(Path, ctx["root"])
    store = cast(_FakeIssueStore, ctx["store"])
    ctx["report"] = migration.run(root, "e0da/example", dry_run=False, docs_issue_store=store)


@then(parsers.parse("{count:d} issues exist in the issue store"))
def then_issue_count(ctx: dict[str, object], count: int) -> None:
    store = cast(_FakeIssueStore, ctx["store"])
    assert len(store.issues) == count


@then(parsers.parse('the root index issue lists "{path1}" and "{path2}"'))
def then_root_index_lists(ctx: dict[str, object], path1: str, path2: str) -> None:
    store = cast(_FakeIssueStore, ctx["store"])
    root = next(i for i in store.issues.values() if "<!-- tau:docs-index -->" in i.body)
    assert path1 in root.body
    assert path2 in root.body


@then(parsers.parse('the file "{path}" is a valid one-line pointer'))
def then_file_is_pointer(ctx: dict[str, object], path: str) -> None:
    root = cast(Path, ctx["root"])
    text = (root / path).read_text(encoding="utf-8")
    assert is_valid_pointer(text) is not None


@then(parsers.parse('"{path}" links to the migrated issue number'))
def then_links_to_issue(ctx: dict[str, object], path: str) -> None:
    root = cast(Path, ctx["root"])
    text = (root / path).read_text(encoding="utf-8")
    assert "(#1" in text


@when("I run the no-prose-docs check")
def when_run_no_prose(ctx: dict[str, object]) -> None:
    root = cast(Path, ctx["root"])
    ctx["no_prose"] = prose.check(root)


@then(parsers.parse('the check fails with violation on "{path}"'))
def then_no_prose_fails(ctx: dict[str, object], path: str) -> None:
    result = cast(prose.NoProseResult, ctx["no_prose"])
    assert not result.ok
    assert any(v.path == path for v in result.violations)


@then(parsers.parse('the check has no violation on "{path}"'))
def then_no_prose_allows(ctx: dict[str, object], path: str) -> None:
    result = cast(prose.NoProseResult, ctx["no_prose"])
    assert not any(v.path == path for v in result.violations)


def test_gh_docs_store_batches_graphql_mutations() -> None:
    calls: list[dict[str, object]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        payload = cast(dict[str, object], json.loads(str(kwargs["input"])))
        calls.append(payload)
        query = str(payload["query"])
        if "createIssue" in query:
            data = {
                "c0": {"issue": {"number": 10, "id": "I_10"}},
                "c1": {"issue": {"number": 11, "id": "I_11"}},
            }
        else:
            data = {"u0": {"issue": {"id": "I_10"}}, "u1": {"issue": {"id": "I_11"}}}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"data": data}), stderr="")

    store = GhDocsIssueStore(run=fake_run, batch_size=10)
    created = store.create_issues_batch(
        "R_1",
        [
            CreateIssueSpec(title="A", body="body a", label_ids=("L_1",)),
            CreateIssueSpec(title="B", body="body b"),
        ],
    )
    assert len(created) == 2
    assert len(calls) == 1
    store.update_issues_batch(
        [
            UpdateIssueSpec(node_id="I_10", body="new a"),
            UpdateIssueSpec(node_id="I_11", body="new b"),
        ]
    )
    assert len(calls) == 2
