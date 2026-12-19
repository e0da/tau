"""OneJev / llama.cpp HTTP adapter implementing ClassifierPort."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, cast
from urllib import error as urllib_error
from urllib import request as urllib_request

from tau.contracts.classification import (
    ClassificationResult,
    ClassifierUnavailableError,
    TaskSpec,
)
from tau.domain.classification import decide_classification, scale_logits_to_probs

HttpPostFn = Callable[[str, dict[str, Any], float], dict[str, Any]]


def _default_post_json(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
    if not url.startswith(("http://", "https://")):
        raise ClassifierUnavailableError(f"unsupported OneJev URL scheme: {url}")
    encoded = json.dumps(body).encode("utf-8")
    req = urllib_request.Request(  # noqa: S310
        url,
        data=encoded,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib_request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib_error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError) as exc:
        msg = f"OneJev classifier backend unavailable at {url}: {exc}"
        raise ClassifierUnavailableError(msg) from exc
    if not isinstance(data, dict):
        raise ClassifierUnavailableError(f"OneJev backend at {url} returned non-object JSON")
    return cast(dict[str, Any], data)


def _extract_scores(
    payload: dict[str, Any],
    key: str,
    label_names: tuple[str, ...],
) -> dict[str, float]:
    raw = payload.get(key)
    if not isinstance(raw, dict):
        return {}
    mapping = cast(dict[object, object], raw)
    return {
        str(k): float(v)
        for k, v in mapping.items()
        if str(k) in label_names and isinstance(v, (int, float))
    }


class OneJevClassifierAdapter:
    """HTTP client for a local OneJev / llama.cpp classification endpoint."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8080",
        *,
        model: str = "onejev-local",
        timeout_seconds: float = 15.0,
        post_json: HttpPostFn | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout = timeout_seconds
        self._post_json = post_json if post_json is not None else _default_post_json

    def classify(self, task: TaskSpec, text: str) -> ClassificationResult:
        """Send classification request to OneJev / llama.cpp and apply domain calibration."""
        label_names = tuple(label.name for label in task.labels)
        request_body: dict[str, Any] = {
            "task": task.name,
            "description": task.description,
            "labels": list(label_names),
            "input": text,
            "temperature": task.composition.temperature,
            "model": self._model,
        }
        url = f"{self._base_url}/v1/classify"
        payload = self._post_json(url, request_body, self._timeout)
        if isinstance(payload.get("probabilities"), dict):
            probs = _extract_scores(payload, "probabilities", label_names)
            if not probs:
                raise ClassifierUnavailableError("OneJev returned empty probabilities")
        else:
            logits = _extract_scores(payload, "logits", label_names)
            if not logits:
                raise ClassifierUnavailableError("OneJev returned neither logits nor probabilities")
            probs = scale_logits_to_probs(logits, temperature=task.composition.temperature)
        return decide_classification(
            task.name,
            probs,
            task.composition,
            model=str(payload.get("model", self._model)),
        )
