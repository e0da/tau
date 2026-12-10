"""Model obligations VI1 to VI3 for TEP-0003's derivation (C4), as Hypothesis properties."""

from __future__ import annotations

import itertools
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from hypothesis import assume, example, given
from hypothesis import strategies as st

from tau.domain.vocabulary import (
    Resource,
    Vocabulary,
    derive,
    event_type,
    parse_action,
    parse_cli,
    parse_event_type,
    parse_module,
    parse_type_id,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SUFFIX = "01jf8m3t6qe8rbn7v2x4k9w0yz"

_word = st.from_regex(r"[ab]{1,2}", fullmatch=True)  # a small alphabet makes collisions likely
_noun = st.lists(_word, min_size=1, max_size=2).map("_".join)


@st.composite
def vocabularies(draw: st.DrawFn) -> Vocabulary:
    """A registry the schema would accept: unique nouns, one namespace level, events apart."""
    nouns = draw(st.lists(_noun, min_size=1, max_size=6, unique=True))
    tops = nouns[: draw(st.integers(1, len(nouns)))]
    resources: dict[str, Resource] = {}
    for noun in nouns:
        parent = None if noun in tops else draw(st.sampled_from(tops))
        plural = draw(st.sampled_from([None, f"{noun}es", f"{noun}en"]))
        resources[noun] = Resource(name=noun, parent=parent, plural=plural)
    verbs = frozenset(draw(st.lists(_word, min_size=1, max_size=3)))
    events = frozenset(draw(st.lists(_word, min_size=1, max_size=3))) - set(resources)
    assume(events)
    vocabulary = Vocabulary(
        resources=resources, verbs=verbs, events=events, type_id_prefixes=frozenset()
    )
    assume(_distinct([r.plural or f"{r.name}s" for r in resources.values()]))
    return vocabulary


def _distinct(values: list[str]) -> bool:
    return len(set(values)) == len(values)


# TEP-0003's seeded VI1 bug: namespace and resource joined with `_` make a_b.c and a.b_c collide.
COLLIDING = Vocabulary(
    resources={
        "a": Resource(name="a"),
        "a_b": Resource(name="a_b"),
        "b_c": Resource(name="b_c", parent="a"),
        "c": Resource(name="c", parent="a_b"),
    },
    verbs=frozenset({"get"}),
    events=frozenset({"created"}),
    type_id_prefixes=frozenset(),
)


@given(vocabularies())
@example(COLLIDING)
def test_vi1_distinct_inputs_derive_distinct_names(vocabulary: Vocabulary) -> None:
    pairs = list(itertools.product(vocabulary.resources, sorted(vocabulary.verbs)))
    derived = [derive(vocabulary, r, v) for r, v in pairs]
    for form in ("action", "cli"):
        assert _distinct([getattr(d, form) for d in derived]), form

    types = [event_type(vocabulary, r, e) for r in vocabulary.resources for e in vocabulary.events]
    assert _distinct(types)

    verb = next(iter(vocabulary.verbs))
    per_resource = [derive(vocabulary, r, verb) for r in vocabulary.resources]
    for form in ("module", "type_id_prefix", "cue_definition", "topic", "collection", "not_found"):
        assert _distinct([getattr(d, form) for d in per_resource]), form


@given(vocabularies())
def test_vi2_a_registered_plural_names_the_collection(vocabulary: Vocabulary) -> None:
    verb = next(iter(vocabulary.verbs))
    for name, resource in vocabulary.resources.items():
        if resource.plural is not None:
            assert derive(vocabulary, name, verb).collection == resource.plural


@given(vocabularies())
def test_vi3_every_derived_name_parses_back(vocabulary: Vocabulary) -> None:
    for r, v in itertools.product(vocabulary.resources, vocabulary.verbs):
        derived = derive(vocabulary, r, v)
        assert parse_action(vocabulary, derived.action) == (r, v)
        assert parse_module(vocabulary, derived.module) == r
        assert parse_cli(vocabulary, derived.cli) == (r, v)
        assert parse_type_id(vocabulary, f"{derived.type_id_prefix}_{SUFFIX}") == r
    for r, e in itertools.product(vocabulary.resources, vocabulary.events):
        assert parse_event_type(vocabulary, event_type(vocabulary, r, e)) == (r, e)


def test_derive_follows_c4_for_a_child_and_a_top_level_resource() -> None:
    vocabulary = Vocabulary(
        resources={
            "repo": Resource(name="repo"),
            "git_hook": Resource(name="git_hook", parent="repo"),
            "bus": Resource(name="bus", plural="buses"),
        },
        verbs=frozenset({"run", "get"}),
        events=frozenset({"created"}),
        type_id_prefixes=frozenset(),
    )

    child = derive(vocabulary, "git_hook", "run")
    assert (child.module, child.action, child.cli) == (
        "app/repo/git_hook.py",
        "repo.git_hook.run",
        "tau repo git-hook run",
    )
    assert (child.type_id_prefix, child.cue_definition, child.topic) == (
        "git_hook",
        "#GitHook",
        "git_hook",
    )
    assert (child.collection, child.not_found) == ("git_hooks", "no such git hook")
    assert event_type(vocabulary, "git_hook", "created") == "tau.repo.git_hook.created"

    top = derive(vocabulary, "bus", "get")
    assert (top.module, top.action, top.cli, top.collection) == (
        "app/bus/__init__.py",
        "bus.get",
        "tau bus get",
        "buses",
    )


@pytest.mark.parametrize(
    ("parse", "text"),
    [
        (parse_action, "repo.hook.run"),
        (parse_action, "git_hook.run"),
        (parse_action, "repo.git_hook.fly"),
        (parse_cli, "tau git-hook run"),
        (parse_cli, "tau repo git_hook run"),
        (parse_cli, "tau"),
        (parse_event_type, "created"),
        (parse_event_type, "tau.repo.git_hook.flew"),
        (parse_type_id, f"hook_{SUFFIX}"),
        (parse_module, "app/repo.py"),
        (parse_module, "app/git_hook.py"),
        (parse_module, "app/repo/git_hook/__init__.py"),
        (parse_module, "app/repo/hook.py"),
        (parse_module, "lib/repo/__init__.py"),
    ],
)
def test_a_name_c4_did_not_derive_is_refused(
    parse: Callable[[Vocabulary, str], object], text: str
) -> None:
    vocabulary = Vocabulary(
        resources={
            "repo": Resource(name="repo"),
            "git_hook": Resource(name="git_hook", parent="repo"),
        },
        verbs=frozenset({"run"}),
        events=frozenset({"created"}),
        type_id_prefixes=frozenset(),
    )
    with pytest.raises(ValueError, match="no such"):
        parse(vocabulary, text)


@pytest.mark.skipif(shutil.which("cue") is None, reason="cue is a mise tool")
def test_vi2_the_registry_derives_every_form_for_every_entry() -> None:
    from tau.adapters.vocabulary import load_vocabulary

    vocabulary = load_vocabulary(REPO_ROOT / "schemas" / "vocabulary.cue")
    assert {"repo", "git_hook", "bus"} <= set(vocabulary.resources)
    for r, v in itertools.product(vocabulary.resources, vocabulary.verbs):
        derived = derive(vocabulary, r, v)
        assert all(getattr(derived, f) for f in derived.__dataclass_fields__)
    collections = [derive(vocabulary, r, "get").collection for r in vocabulary.resources]
    assert _distinct(collections)
    for r, e in itertools.product(vocabulary.resources, vocabulary.events):
        assert parse_event_type(vocabulary, event_type(vocabulary, r, e)) == (r, e)
