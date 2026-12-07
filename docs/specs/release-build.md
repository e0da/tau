---
id: spec-release-build
kind: spec
status: active
title: Release Build CLI and Workflow Specification
applies_to: repo
depends_on:
  - adr-0003
  - model-0002-release-pipeline
  - workflow-releases-and-deprecation
evidence:
  - docs/specs/release-build.feature
---

# Release Build Specification

Single-command release builder (`mise run release:build <tag>`) for the flat `py/tau/` monorepo.

Executable BDD scenarios live in [release-build.feature](release-build.feature) and execute via `pytest-bdd` (`py/tests/test_release_bdd.py`) in `mise run test`.
