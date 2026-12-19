"""Filesystem adapter for atomic deck.jsonl, append-only ledger.jsonl, and policy loading."""

from __future__ import annotations

import json
import tempfile
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from tau.contracts.deck import DeckError, DeckPolicy, PolicyRule


def _parse_policy_rule(entry: object) -> PolicyRule:
    if not isinstance(entry, Mapping):
        raise DeckError("Each policy_rules entry must be an object")
    rule_map = cast(Mapping[str, object], entry)
    name = rule_map.get("name")
    action = rule_map.get("action")
    if not isinstance(name, str) or not name.strip():
        raise DeckError("Policy rule missing non-empty 'name'")
    if not isinstance(action, str) or not action.strip():
        raise DeckError(f"Policy rule '{name}' missing non-empty 'action'")
    kind = rule_map.get("kind")
    concern = rule_map.get("concern")
    ask_contains = rule_map.get("ask_contains")
    return PolicyRule(
        name=name,
        action=action,
        kind=kind if isinstance(kind, str) else None,
        concern=concern if isinstance(concern, str) else None,
        ask_contains=ask_contains if isinstance(ask_contains, str) else None,
    )


def _parse_policy_mapping(raw: Mapping[str, object]) -> DeckPolicy:
    forbidden_raw = raw.get("forbidden_kinds", ())
    if not isinstance(forbidden_raw, (list, tuple)):
        raise DeckError("Policy 'forbidden_kinds' must be a list of strings")
    forbidden = tuple(str(item) for item in cast(list[object], forbidden_raw))

    rules_raw = raw.get("policy_rules", ())
    if not isinstance(rules_raw, (list, tuple)):
        raise DeckError("Policy 'policy_rules' must be a list of objects")
    rules = tuple(_parse_policy_rule(entry) for entry in cast(list[object], rules_raw))

    req_raw = raw.get("required_evidence", {})
    if not isinstance(req_raw, Mapping):
        raise DeckError("Policy 'required_evidence' must be an object")
    req_pairs: list[tuple[str, tuple[str, ...]]] = []
    for kind_key, keys_val in cast(Mapping[str, object], req_raw).items():
        if not isinstance(keys_val, (list, tuple)):
            raise DeckError(f"required_evidence['{kind_key}'] must be a list of strings")
        req_pairs.append((str(kind_key), tuple(str(k) for k in cast(list[object], keys_val))))

    return DeckPolicy(
        forbidden_kinds=forbidden,
        policy_rules=rules,
        required_evidence=tuple(req_pairs),
    )


def load_policy(policy_path: Path | None) -> DeckPolicy:
    if policy_path is None:
        return DeckPolicy()
    if not policy_path.is_file():
        raise DeckError(f"Policy file not found: {policy_path}")
    text = policy_path.read_text(encoding="utf-8")
    try:
        if policy_path.suffix.lower() == ".toml":
            parsed: object = tomllib.loads(text)
        else:
            parsed = json.loads(text)
    except (json.JSONDecodeError, tomllib.TOMLDecodeError) as exc:
        raise DeckError(f"Failed to parse policy file {policy_path}: {exc}") from exc
    if not isinstance(parsed, Mapping):
        raise DeckError(f"Policy file {policy_path} must contain an object")
    return _parse_policy_mapping(cast(Mapping[str, object], parsed))


class FsDeckStore:
    """Atomic JSONL deck store with append-only sibling event ledger."""

    def read_raw_lines(self, deck_path: Path, *, allow_missing: bool = False) -> tuple[str, ...]:
        if not deck_path.exists():
            if allow_missing:
                return ()
            raise DeckError(f"Deck file not found: {deck_path}")
        if not deck_path.is_file():
            raise DeckError(f"Deck path is not a file: {deck_path}")
        return tuple(deck_path.read_text(encoding="utf-8").splitlines())

    def write_lines_atomic(self, deck_path: Path, lines: tuple[str, ...]) -> None:
        deck_path.parent.mkdir(parents=True, exist_ok=True)
        payload = ("\n".join(lines) + "\n") if lines else ""
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=deck_path.parent,
                prefix=f".{deck_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                tmp_path = Path(handle.name)
                handle.write(payload)
                handle.flush()
            tmp_path.replace(deck_path)
            tmp_path = None
        except OSError as exc:
            raise DeckError(f"Failed to write deck file {deck_path}: {exc}") from exc
        finally:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

    def append_ledger(self, ledger_path: Path, event: Mapping[str, object]) -> None:
        line = json.dumps(dict(event), separators=(",", ":")) + "\n"
        try:
            ledger_path.parent.mkdir(parents=True, exist_ok=True)
            with ledger_path.open("a", encoding="utf-8") as handle:
                handle.write(line)
                handle.flush()
        except OSError as exc:
            raise DeckError(f"Failed to append ledger {ledger_path}: {exc}") from exc

    def load_policy(self, policy_path: Path | None) -> DeckPolicy:
        return load_policy(policy_path)
