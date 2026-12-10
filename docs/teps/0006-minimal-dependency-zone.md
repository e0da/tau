---
id: tep-0006
kind: tep
status: shelved
title: A Minimal-Dependency Zone
applies_to: repo
depends_on:
  - tep-0000
  - tep-0004
occurrences:
  - date: 2026-12-10
    ref: https://github.com/e0da/tau/blob/main/docs/teps/0006-minimal-dependency-zone.md
    note: "An agent wanted a scripts/ directory for low-level commands. Asking why raised the question of whether tau needs a mode that runs with no installed dependencies."
---

# TEP-0006: A Minimal-Dependency Zone

## Summary

A **minimal-dependency zone** would be a fenced part of `py/tau/` whose modules import only the Python standard library, enforced by an import-linter contract. Build-critical, low-level commands (setting up the toolchain, checking a lockfile, recovering a broken environment) would live there and run with whatever Python is on the machine, outside the main layer hierarchy (TEP-0004) and before any dependency is installed.

This TEP is **shelved**: the idea is recorded so it isn't proposed again from scratch, and it is not being pursued.

## Motivation

The question came from an agent asking for a `scripts/` directory. The reason behind that request is a fair one: some commands have to work before tau's dependencies are installed, or when they are broken, and a module that imports a third-party library can't run then.

A zone would answer that without a separate `scripts/` tree:

- Its modules could import only the standard library and each other. An import-linter `forbidden` contract would refuse anything else, so the rule holds without review.
- It would sit beside the layers TEP-0004 defines, not inside them, so the zone's commands depend on nothing the layers build.
- A command in it could run as `python -m tau.<zone>.<command>` with any Python of the supported version.

## Why it is shelved

The only benefit is running commands with Python's standard library and nothing installed: for example, running some tests before setup. In practice that never comes up. mise installs the toolchain, uv installs the dependencies from the lockfile, and the build makes both reproducible, so "the dependencies aren't there yet" is a short, rare state.

Against that, a zone has a standing cost: a second set of rules about what code may import, and commands written without the libraries the rest of tau uses.

It's cleaner to make tau's tooling as rich and integrated as it needs to be. If a command does fail in the gap while dependencies change, handle that as an edge case and learn from it (a miss, routed and fixed with a check that fails first), rather than fence off a class of problems that hasn't been much of a risk.

## Reviving it

Move this TEP back to `draft` when occurrences show the gap costing real work: a command that had to run with no dependencies and couldn't, more than once. Add each one to `occurrences`. The check, if it is ever accepted, would be the import-linter contract that refuses a non-standard-library import inside the zone.
