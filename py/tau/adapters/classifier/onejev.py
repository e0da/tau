"""Native OneJev / Flide HTTP adapter speaking POST /v1/systemone and GET /v1/models."""

from __future__ import annotations

import base64
import json
import mimetypes
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, cast
from urllib import error as urllib_error
from urllib import request as urllib_request

from tau.contracts.classification import (
    ClassificationResult,
    ClassifierUnavailableError,
    TaskSpec,
)
from tau.domain.classification import decide_choice, decide_noul, decide_score

HttpPostFn = Callable[[str, dict[str, Any], float], dict[str, Any]]
HttpGetFn = Callable[[str, float], dict[str, Any]]
_BINARY_LABEL_COUNT = 2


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
        raise ClassifierUnavailableError(msg, reason_code="unavailable") from exc
    if not isinstance(data, dict):
        raise ClassifierUnavailableError(f"OneJev backend at {url} returned non-object JSON")
    return cast(dict[str, Any], data)


def _default_get_json(url: str, timeout: float) -> dict[str, Any]:
    if not url.startswith(("http://", "https://")):
        raise ClassifierUnavailableError(f"unsupported OneJev URL scheme: {url}")
    req = urllib_request.Request(url, method="GET")  # noqa: S310
    try:
        with urllib_request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib_error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError) as exc:
        msg = f"OneJev classifier backend unavailable at {url}: {exc}"
        raise ClassifierUnavailableError(msg, reason_code="unavailable") from exc
    if not isinstance(data, dict):
        raise ClassifierUnavailableError(f"OneJev backend at {url} returned non-object JSON")
    return cast(dict[str, Any], data)


def _encode_image_media(image_path: Path) -> dict[str, str]:
    if not image_path.is_file():
        raise ClassifierUnavailableError(f"image file not found: {image_path}")
    mime, _ = mimetypes.guess_type(str(image_path))
    mime_type = mime or "image/png"
    raw = image_path.read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")
    return {"type": "image", "data": f"data:{mime_type};base64,{b64}"}


def _build_question_payload(task: TaskSpec) -> dict[str, Any]:
    instructions = task.instructions or task.description
    if task.kind == "noul":
        payload: dict[str, Any] = {"type": "noul", "instructions": instructions}
        if task.noul_criteria is not None:
            criteria: dict[str, str] = {}
            if task.noul_criteria.true:
                criteria["true"] = task.noul_criteria.true
            if task.noul_criteria.false:
                criteria["false"] = task.noul_criteria.false
            if criteria:
                payload["criteria"] = criteria
        return payload
    if task.kind == "score":
        return {
            "type": "score",
            "instructions": instructions,
            "criteria": list(task.score_levels),
        }
    return {
        "type": "choice",
        "instructions": instructions,
        "criteria": {label.name: label.description for label in task.labels},
    }


def _extract_names_from_entries(raw: object, key: str) -> list[str]:
    if not isinstance(raw, list):
        return []
    names: list[str] = []
    for entry in cast(list[object], raw):
        if isinstance(entry, dict):
            val = cast(dict[object, object], entry).get(key)
            if isinstance(val, str) and val:
                names.append(val)
        elif isinstance(entry, str) and entry:
            names.append(entry)
    return names


def _extract_model_names(payload: dict[str, Any]) -> tuple[str, ...]:
    return tuple(
        _extract_names_from_entries(payload.get("models"), "name")
        + _extract_names_from_entries(payload.get("data"), "id")
    )


def _extract_float_map(raw: object) -> dict[str, float]:
    if not isinstance(raw, dict):
        return {}
    mapping = cast(dict[object, object], raw)
    return {
        str(k): float(v)
        for k, v in mapping.items()
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    }


def _parse_answer(
    task: TaskSpec,
    answer: dict[str, Any],
    *,
    model: str,
) -> ClassificationResult:
    if task.kind == "noul":
        raw_noul = answer.get("noul")
        if not isinstance(raw_noul, (int, float)) or isinstance(raw_noul, bool):
            raise ClassifierUnavailableError(
                f"OneJev /v1/systemone noul answer for {task.name!r} missing numeric 'noul'"
            )
        yes_label = task.labels[0].name if len(task.labels) >= _BINARY_LABEL_COUNT else "yes"
        no_label = task.labels[1].name if len(task.labels) >= _BINARY_LABEL_COUNT else "no"
        return decide_noul(
            task.name,
            float(raw_noul),
            task.composition,
            model=model,
            labels=(yes_label, no_label),
        )
    if task.kind == "score":
        probs = _extract_float_map(answer.get("probabilities"))
        if not probs:
            raise ClassifierUnavailableError(
                f"OneJev /v1/systemone score answer for {task.name!r} missing 'probabilities'"
            )
        raw_score = answer.get("score")
        expected_score = (
            float(raw_score)
            if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool)
            else None
        )
        raw_legend = answer.get("legend")
        legend = (
            {str(k): str(v) for k, v in cast(dict[object, object], raw_legend).items()}
            if isinstance(raw_legend, dict)
            else {str(i): lvl for i, lvl in enumerate(task.score_levels)}
        )
        return decide_score(
            task.name,
            probs,
            task.composition,
            expected_score=expected_score,
            legend=legend,
            model=model,
        )
    probs = _extract_float_map(answer.get("probabilities"))
    if not probs:
        raise ClassifierUnavailableError(
            f"OneJev /v1/systemone choice answer for {task.name!r} missing 'probabilities'"
        )
    return decide_choice(task.name, probs, task.composition, model=model)


def _attach_image_media(
    state: str | dict[str, Any],
    image_paths: Sequence[Path],
) -> tuple[str | dict[str, Any], list[dict[str, str]]]:
    if not image_paths:
        return state, []
    media = [_encode_image_media(path) for path in image_paths]
    if not isinstance(state, str):
        return state, media
    start_idx = 0 if "<image:0>" in state else 1
    missing_tags = [
        f"<image:{idx}>"
        for idx in range(start_idx, start_idx + len(image_paths))
        if f"<image:{idx}>" not in state
    ]
    next_state = f"{' '.join(missing_tags)}\n{state}" if missing_tags else state
    return next_state, media


class OneJevClassifierAdapter:
    """HTTP client for OneJev / Flide native POST /v1/systemone and GET /v1/models."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8000",
        *,
        model: str = "onejev-local",
        timeout_seconds: float = 30.0,
        debias: int = 1,
        post_json: HttpPostFn | None = None,
        get_json: HttpGetFn | None = None,
    ) -> None:
        if debias < 1:
            raise ValueError(f"debias must be >= 1, got {debias}")
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout = timeout_seconds
        self._debias = debias
        self._post_json = post_json if post_json is not None else _default_post_json
        self._get_json = get_json if get_json is not None else _default_get_json

    def check_model_identity(self, expected_model: str | None = None) -> str:
        """Verify served model via GET /v1/models; fail closed on unreachable or mismatch."""
        url = f"{self._base_url}/v1/models"
        payload = self._get_json(url, self._timeout)
        served = _extract_model_names(payload)
        if not served:
            raise ClassifierUnavailableError(
                f"OneJev GET /v1/models at {url} returned no served models",
                reason_code="unavailable",
            )
        if expected_model is not None and expected_model not in served:
            raise ClassifierUnavailableError(
                f"wrong_model: expected {expected_model!r}, but {url} serves {list(served)!r}",
                reason_code="wrong_model",
            )
        return expected_model if expected_model is not None else served[0]

    def classify_bundle(
        self,
        state: str | dict[str, Any],
        tasks: Sequence[TaskSpec],
        *,
        image_paths: Sequence[Path] = (),
        expected_model: str | None = None,
    ) -> tuple[ClassificationResult, ...]:
        """Evaluate multiple questions over one shared state in ONE POST /v1/systemone request."""
        if not tasks:
            return ()
        if expected_model is not None:
            self.check_model_identity(expected_model)

        request_state, media = _attach_image_media(state, image_paths)
        request_body: dict[str, Any] = {
            "state": request_state,
            "questions": {task.name: _build_question_payload(task) for task in tasks},
        }
        if media:
            request_body["media"] = media

        url = f"{self._base_url}/v1/systemone"
        if self._debias > 1:
            url = f"{url}?debias={self._debias}"
        payload = self._post_json(url, request_body, self._timeout)
        raw_answers = payload.get("answers")
        if not isinstance(raw_answers, dict):
            raise ClassifierUnavailableError(
                f"OneJev /v1/systemone at {url} returned missing or non-object 'answers'"
            )
        answers = cast(dict[str, object], raw_answers)
        served_model = str(payload.get("model", self._model))

        results: list[ClassificationResult] = []
        for task in tasks:
            raw_ans = answers.get(task.name)
            if not isinstance(raw_ans, dict):
                raise ClassifierUnavailableError(
                    f"OneJev /v1/systemone at {url} omitted answer for question {task.name!r}"
                )
            results.append(_parse_answer(task, cast(dict[str, Any], raw_ans), model=served_model))
        return tuple(results)

    def classify(
        self,
        task: TaskSpec,
        text: str,
        *,
        image_path: Path | None = None,
    ) -> ClassificationResult:
        """Send a single-question POST /v1/systemone request and apply domain calibration."""
        images = (image_path,) if image_path is not None else ()
        return self.classify_bundle(text, (task,), image_paths=images)[0]
