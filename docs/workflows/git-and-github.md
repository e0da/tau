---
id: workflow-git-and-github
kind: workflow
status: active
title: Git, Conventional Commits, Stacked PRs, and GitHub Hygiene
applies_to: repo
---

# Git & GitHub Workflow

## Commit Messages (Conventional Commits)

Automated changelog generation and SemVer calculation rely on structured commit messages:

```text
<type>(<scope>): <imperative summary>
```

- **Types:** `feat`, `fix`, `refactor`, `perf`, `test`, `docs`, `ci`, `build`, `chore`
- **Scopes:** package slug (`tau-core`, `vidcut`), workspace (`py`, `rs`), or repo area (`repo`, `adr`, `docs`, `ci`, `schemas`)
- **Breaking changes:** append `!` after scope (`feat(tau-core)!: ...`) or include a `BREAKING CHANGE:` footer.

## Branches & Stacked PRs

- Use **`gh-stack`** for multi-part work so each PR stays small, focused, and independently reviewable.
- Keep `main` always green; never force-push `main`.
- Prefer small, atomic commits that each pass local fast checks.

## Pull Requests

- Fill out `.github/PULL_REQUEST_TEMPLATE.md` concisely—leave out filler, keep the receipts (Red-Green evidence, Defense line, Principles cited).
- Verify no secrets, unencrypted `.env` files, work IP, or private `theta`/`psi`/`ops` references appear in the diff before pushing.

## Releases & Tags

- Release tags are single annotated, SSH-signed tags (`git tag -s <pkg>/vX.Y.Z`) protected by GitHub Tag Rulesets.
- Never delete or force-repoint a published release tag.
