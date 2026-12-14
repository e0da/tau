"""Bind the GitHub sensor spec to model-0009 and the closed sensor schema."""

from __future__ import annotations

import subprocess
from pathlib import Path

import test_github_sensor_model as model
from pytest_bdd import scenarios, then, when

_ROOT = Path(__file__).resolve().parents[2]
_FIXTURES = _ROOT / "schemas/conformance/github-sensor"
scenarios(str(_ROOT / "docs/specs/github-sensor.feature"))


@when("the sensor model explores changes across a disconnect")
@when("the sensor model explores a reconcile that republishes a version")
@when("the sensor model explores a late event arriving after a reconcile")
@when("the sensor model explores a hook whose bus read fails")
@when("a change is routed by its visibility")
def explore() -> None:
    """The model explores exhaustively on each check; nothing to set up."""


@then("the cache can always catch up with GitHub")
def cache_catches_up() -> None:
    assert not model.stuck(model.Protocol())


@then("without any reconcile a change is lost")
def edge_only_loses() -> None:
    buggy = model.Protocol(reconcile_on_attach=False, reconcile_interval=False)
    assert model.stuck(buggy)


def _states(**defect: bool) -> set[model.State]:
    seen, _ = model.explore(model.Protocol(**defect))
    return seen


@then("no version is injected twice")
def at_most_once() -> None:
    assert all(len(s.injected) == len(set(s.injected)) for s in _states())


@then("deduping on the message id injects a version twice")
def dedupe_on_id() -> None:
    assert any(len(s.injected) != len(set(s.injected)) for s in _states(dedupe_by_key=False))


@then("the agent never works on a stale head")
def newest_head() -> None:
    assert not any(s.stale_act for s in _states())


@then("letting the last delivered head win works on a stale head")
def last_wins() -> None:
    assert any(s.stale_act for s in _states(act_on_newest=False))


@then("the turn is never blocked")
def fails_open() -> None:
    assert not any(s.blocked for s in _states())


@then("failing closed blocks the turn")
def fails_closed() -> None:
    assert any(s.blocked for s in _states(fail_open=False))


@then("a private change goes to a private topic")
def private_topic() -> None:
    assert model.topic(model.Protocol(), "private") == "private"


@then("a change of unknown visibility is refused")
def unknown_refused() -> None:
    assert model.topic(model.Protocol(), None) is None


@then("defaulting unknown visibility to public leaks it")
def unknown_leaks() -> None:
    leaky = model.Protocol(fail_closed_on_unknown=False)
    assert model.topic(leaky, None) == "public"


def _vet(fixture: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["cue", "vet", "schemas/github-sensor.cue", str(fixture), "-d", "#SensorChange"],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


@when("each conformance fixture is checked against the closed schema")
def fixtures_exist() -> None:
    assert sorted(p.name for p in (_FIXTURES / "reject").glob("*.json")) == [
        "extra-field.json",
        "order-missing.json",
        "visibility-missing.json",
        "visibility-null.json",
    ]


@then("every accept fixture validates")
def accepts() -> None:
    accept = sorted((_FIXTURES / "accept").glob("*.json"))
    assert accept
    for fixture in accept:
        run = _vet(fixture)
        assert run.returncode == 0, run.stdout + run.stderr


@then("every reject fixture fails, including a missing or null visibility and a missing order")
def rejects() -> None:
    for fixture in sorted((_FIXTURES / "reject").glob("*.json")):
        assert _vet(fixture).returncode != 0, fixture.name
