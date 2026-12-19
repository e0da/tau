"""Filesystem content-hash cache partitioned by cache_scope."""

from __future__ import annotations

import json
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Literal, cast

from tau.contracts.classification import CacheKey, LadderRungResult, RungStatus
from tau.domain.classification import hash_text, validate_cache_scope


def _scope_dir_name(scope_value: str) -> str:
    validated = validate_cache_scope(scope_value).value
    return validated.replace(":", "__")


class FsContentHashCache:
    """Atomic, cache_scope-partitioned filesystem cache implementing ContentHashCachePort."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def _entry_path(self, key: CacheKey) -> Path:
        scope_dir = _scope_dir_name(key.cache_scope.value)
        digest = hash_text(
            f"{key.content_hash}:{key.rule_hash}:{key.cache_scope.value}"
            f":{key.model}:{key.quant}:{key.server_build}"
        )
        return self._root / scope_dir / f"{digest}.json"

    def get(self, key: CacheKey) -> LadderRungResult | None:
        """Return cached LadderRungResult if exact key exists in its scope partition."""
        path = self._entry_path(key)
        if not path.is_file():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        if (
            raw.get("cache_scope") != key.cache_scope.value
            or raw.get("content_hash") != key.content_hash
            or raw.get("rule_hash") != key.rule_hash
            or raw.get("model", "") != key.model
            or raw.get("quant", "") != key.quant
            or raw.get("server_build", "") != key.server_build
        ):
            return None
        item = raw["result"]
        raw_probs = item.get("probabilities", {})
        probs = (
            {
                str(k): float(v)
                for k, v in cast(dict[object, object], raw_probs).items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            }
            if isinstance(raw_probs, dict)
            else {}
        )
        return LadderRungResult(
            name=str(item["name"]),
            kind=cast(Literal["deterministic", "classifier"], item["kind"]),
            status=cast(RungStatus, item["status"]),
            blocked=bool(item["blocked"]),
            advisory_warning=bool(item["advisory_warning"]),
            escalated_cold_review=bool(item["escalated_cold_review"]),
            abstained=bool(item["abstained"]),
            cache_hit=True,
            reason=str(item.get("reason", "")),
            confidence=item.get("confidence"),
            predicted_label=item.get("predicted_label"),
            probabilities=probs,
            p_yes=item.get("p_yes"),
            expected_score=item.get("expected_score"),
        )

    def put(self, key: CacheKey, result: LadderRungResult) -> None:
        """Atomically persist LadderRungResult inside its cache_scope directory."""
        path = self._entry_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "content_hash": key.content_hash,
            "rule_hash": key.rule_hash,
            "cache_scope": validate_cache_scope(key.cache_scope.value).value,
            "model": key.model,
            "quant": key.quant,
            "server_build": key.server_build,
            "result": asdict(result),
        }
        encoded = json.dumps(payload, sort_keys=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".tmp-",
            suffix=".json",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(encoded)
        try:
            tmp_path.replace(path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
