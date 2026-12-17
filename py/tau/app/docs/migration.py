"""Application action for two-pass big-bang docs migration (`docs.migrate`)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from tau.adapters.docs_fs import tracked_texts
from tau.adapters.gh_docs import GhDocsIssueStore
from tau.contracts.docs_migration import (
    CreateIssueSpec,
    DocsIssueStore,
    ExistingIssue,
    RepoMetadata,
    UpdateIssueSpec,
)
from tau.domain.docs_migration import (
    INDEX_MARKER,
    InventoryEntry,
    IssueKind,
    MigrationInventory,
    build_inventory,
    extract_doc_title,
    format_pointer,
    parse_migrated_from,
    render_issue_body,
    render_root_index_body,
    rewrite_doc_links,
)


@dataclass(frozen=True, slots=True)
class MigrationReport:
    repo: str
    dry_run: bool
    inventory: MigrationInventory
    path_to_issue: dict[str, int]
    index_issue: int | None
    created_count: int
    updated_files: tuple[str, ...]


def _existing_index(
    existing: tuple[ExistingIssue, ...],
) -> tuple[dict[str, ExistingIssue], ExistingIssue | None]:
    by_path: dict[str, ExistingIssue] = {}
    root_index: ExistingIssue | None = None
    for issue in existing:
        if INDEX_MARKER in issue.body:
            root_index = issue
        migrated_path = parse_migrated_from(issue.body)
        if migrated_path is not None:
            by_path[migrated_path] = issue
    return by_path, root_index


def _label_ids_for(meta: RepoMetadata, kind: IssueKind) -> tuple[str, ...]:
    label_id = meta.label_ids.get(kind)
    return (label_id,) if label_id else ()


def _pass1_create(
    repo: str,
    to_migrate: tuple[InventoryEntry, ...],
    texts_by_path: dict[str, str],
    store: DocsIssueStore,
) -> _Pass1Result:
    meta = store.repo_metadata(repo)
    existing_by_path, existing_root = _existing_index(store.list_existing_issues(repo))
    path_issues: dict[str, tuple[int, str]] = {}
    to_create: list[tuple[str | None, CreateIssueSpec]] = []

    for entry in to_migrate:
        if entry.path in existing_by_path:
            ex = existing_by_path[entry.path]
            path_issues[entry.path] = (ex.number, ex.node_id)
            continue
        content = texts_by_path[entry.path]
        kind: IssueKind = entry.issue_kind or "documentation"
        spec = CreateIssueSpec(
            title=extract_doc_title(entry.path, content),
            body=render_issue_body(entry.path, content),
            label_ids=_label_ids_for(meta, kind),
        )
        to_create.append((entry.path, spec))

    if existing_root is None:
        index_labels = _label_ids_for(meta, "documentation")
        to_create.append(
            (
                None,
                CreateIssueSpec(
                    title=f"Documentation Index ({repo})",
                    body=f"{INDEX_MARKER}\n",
                    label_ids=index_labels,
                ),
            )
        )

    created = (
        store.create_issues_batch(meta.repo_id, [s for _, s in to_create]) if to_create else ()
    )
    root_pair = (existing_root.number, existing_root.node_id) if existing_root else (0, "")
    for (path, _), created_issue in zip(to_create, created, strict=True):
        if path is None:
            root_pair = (created_issue.number, created_issue.node_id)
        else:
            path_issues[path] = (created_issue.number, created_issue.node_id)

    return _Pass1Result(
        path_issues=path_issues,
        root_pair=root_pair,
        created_count=len(created),
        existing_by_path=existing_by_path,
    )


@dataclass(frozen=True, slots=True)
class _Pass1Result:
    path_issues: dict[str, tuple[int, str]]
    root_pair: tuple[int, str]
    created_count: int
    existing_by_path: dict[str, ExistingIssue]


def _pass2_rewrite(
    root: Path,
    repo: str,
    inventory: MigrationInventory,
    texts_by_path: dict[str, str],
    pass1: _Pass1Result,
    store: DocsIssueStore,
) -> tuple[dict[str, int], tuple[str, ...]]:
    path_to_issue: dict[str, int] = {
        e.path: e.pointer_issue for e in inventory.pointers if e.pointer_issue is not None
    }
    for path, (num, _) in pass1.path_issues.items():
        path_to_issue[path] = num

    updates: list[UpdateIssueSpec] = []
    index_rows: list[tuple[str, int, IssueKind, str]] = []
    for entry in inventory.to_migrate:
        num, node_id = pass1.path_issues[entry.path]
        raw = texts_by_path[entry.path]
        rewritten = rewrite_doc_links(render_issue_body(entry.path, raw), entry.path, path_to_issue)
        updates.append(UpdateIssueSpec(node_id=node_id, body=rewritten))
        kind: IssueKind = entry.issue_kind or "documentation"
        index_rows.append((entry.path, num, kind, extract_doc_title(entry.path, raw)))

    for entry in inventory.pointers:
        ex = pass1.existing_by_path.get(entry.path)
        if ex is not None:
            pointer_kind: IssueKind = "adr" if "/adrs/" in f"/{entry.path}" else "documentation"
            index_rows.append((entry.path, ex.number, pointer_kind, ex.title))

    updates.append(
        UpdateIssueSpec(node_id=pass1.root_pair[1], body=render_root_index_body(repo, index_rows))
    )
    store.update_issues_batch(updates)

    updated_files: list[str] = []
    for entry in inventory.core:
        old_text = texts_by_path[entry.path]
        new_text = rewrite_doc_links(old_text, entry.path, path_to_issue)
        if new_text != old_text:
            (root / entry.path).write_text(new_text, encoding="utf-8")
            updated_files.append(entry.path)

    for entry in inventory.to_migrate:
        num = path_to_issue[entry.path]
        (root / entry.path).write_text(format_pointer(num), encoding="utf-8")
        updated_files.append(entry.path)

    return path_to_issue, tuple(sorted(updated_files))


def run(
    root: Path,
    repo: str,
    *,
    dry_run: bool = False,
    docs_issue_store: DocsIssueStore | None = None,
) -> MigrationReport:
    """Inventory docs and optionally execute two-pass migration to GitHub issues."""
    tracked = tracked_texts(root)
    texts_by_path = dict(tracked)
    inventory = build_inventory(tracked)
    if dry_run:
        return MigrationReport(
            repo=repo,
            dry_run=True,
            inventory=inventory,
            path_to_issue={},
            index_issue=None,
            created_count=0,
            updated_files=(),
        )
    store = docs_issue_store or GhDocsIssueStore()
    pass1 = _pass1_create(repo, inventory.to_migrate, texts_by_path, store)
    path_to_issue, updated_files = _pass2_rewrite(
        root, repo, inventory, texts_by_path, pass1, store
    )
    return MigrationReport(
        repo=repo,
        dry_run=False,
        inventory=inventory,
        path_to_issue=path_to_issue,
        index_issue=pass1.root_pair[0],
        created_count=pass1.created_count,
        updated_files=updated_files,
    )
