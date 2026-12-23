---
id: guide-plain-language
kind: guide
status: active
title: Plain-Language and Structural Text Hygiene (ISO 24495-1)
applies_to: repo
depends_on:
  - guide-git-and-github
---

# Plain-Language and Structural Text Hygiene (ISO 24495-1)

All repository documentation, release notes, pull request bodies, and issues follow ISO 24495-1 plain-language principles so readers can find, understand, and act on what changed without decoding jargon walls or run-on paragraphs.

## Four Principles

1. **Relevant:** Lead with what changed and why it matters to the reader, not internal implementation history.
2. **Findable:** Use scannable headings and real Markdown lists whenever enumerating three or more items, steps, or conditions. Write lists as lists, not comma-separated prose.
3. **Understandable:** Prefer concrete, everyday wording over internal jargon, codewords, or unexplained TEP numbers. Define domain terms on first use or link to [GLOSSARY.md](../GLOSSARY.md).
4. **Usable:** Keep sentences short and direct, state clear next actions, and preserve clickable links.

## Issue and Pull Request References

- **In `## Related` lists:** Put one bare `#N` (or `owner/repo#N`) per bullet so GitHub renders the live status icon and full title cleanly. Do not pack multiple references onto one bullet, and do not add a redundant parenthetical restating the issue title.
- **Inline in prose:** Use bare `#N` (same-repo) and `owner/repo#N` (cross-repo) so GitHub autolinks them natively. Do not wrap references in backticks (which breaks linking) and do not write redundant manual markdown hyperlinks.

## Mechanical Enforcement

- `tau pr check` enforces `## Related` list hygiene via `related_section_errors` in `py/tau/domain/pr_gate.py`, rejecting bullets that pack multiple `#N` or `owner/repo#N` references onto a single line.
- `mise run docs:check` validates front-matter metadata and `docs/INDEX.md` registration for this guide.
