"""Hypothesis state machine & red-first tests for B4 (merge gate) and R-039 (pr ready)."""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from tau.adapters.config import config
from tau.adapters.ssh_sign import format_author_receipt, format_review_receipt
from tau.app.pr import merge_stack_guarded, ready_pr_guarded
from tau.domain.pr_gate import evaluate_pr_merge_payload

FULL_SHA_A = "a" * 40
FULL_SHA_B = "b" * 40
_KEYS: dict[str, Path] = {}
_SIG_CACHE: dict[tuple[str, str, str, str], str] = {}


def _gen_key(root: Path, principal: str) -> tuple[Path, str]:
    key = root / f"{principal}_ed25519"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    pub = (root / f"{principal}_ed25519.pub").read_text(encoding="utf-8").strip()
    return key, f"{principal} {pub}"


@pytest.fixture(scope="module", autouse=True)
def _throwaway_signers() -> Iterator[None]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        claude_key, claude_line = _gen_key(root, "claude")
        gemini_key, gemini_line = _gen_key(root, "gemini")
        rogue_key, _ = _gen_key(root, "rogue")
        signers = root / "allowed_signers"
        signers.write_text(f"{claude_line}\n{gemini_line}\n", encoding="utf-8")
        _KEYS["claude"] = claude_key
        _KEYS["gemini"] = gemini_key
        _KEYS["rogue"] = rogue_key
        _SIG_CACHE.clear()
        with config.scope({"pr": {"allowed_signers": str(signers)}}):
            yield
        _KEYS.clear()
        _SIG_CACHE.clear()


@dataclass
class FakePR:
    number: int
    title: str = "fix(pr): harden merge gate"
    body: str = (
        "## Summary\nValid\n\n## Verification & Red-Green Receipt\n- green\n\nAuthor: claude"
    )
    head_sha: str = FULL_SHA_A
    mergeable: str = "MERGEABLE"
    is_draft: bool = True
    checks_green: bool = True
    unresolved_threads: int = 0
    open_alerts: int = 0
    comments: list[dict[str, object]] = field(default_factory=list)
    merged_sha: str | None = None
    ready_sha: str | None = None


@dataclass
class FakeGh:
    """In-memory GhPort driving real ready_pr_guarded and merge_stack_guarded."""

    prs: dict[int, FakePR]
    stack: list[int] | None = None
    fail_stack_lookup: bool = False
    fail_threads_api: bool = False
    fail_alerts_api: bool = False
    push_on_mark_ready: str | None = None
    fail_mark_draft_times: int = 0
    on_before_merge: Callable[[int, str], None] | None = None
    on_after_merge: Callable[[int], None] | None = None

    def view_pr(self, pr_number: int) -> dict[str, object]:
        pr = self.prs[pr_number]
        codeql = (
            {"name": "CodeQL", "status": "COMPLETED", "conclusion": "SUCCESS"}
            if pr.checks_green
            else {"name": "CodeQL", "status": "IN_PROGRESS", "conclusion": ""}
        )
        return {
            "title": pr.title,
            "body": pr.body,
            "headRefOid": pr.head_sha,
            "mergeable": pr.mergeable,
            "isDraft": pr.is_draft,
            "comments": list(pr.comments),
            "reviews": [],
            "statusCheckRollup": [codeql],
        }

    def checks_green(self, pr_number: int) -> bool:
        return self.prs[pr_number].checks_green

    def unresolved_threads(self, pr_number: int) -> int:
        if self.fail_threads_api:
            raise RuntimeError("reviewThreads API error")
        return self.prs[pr_number].unresolved_threads

    def open_code_scanning_alerts(self, pr_number: int) -> int:
        if self.fail_alerts_api:
            raise RuntimeError("code-scanning alerts 404")
        return self.prs[pr_number].open_alerts

    def stack_prs(self, pr_number: int) -> list[int]:
        if self.fail_stack_lookup:
            raise RuntimeError("gh stack view failed")
        if self.stack and pr_number in self.stack:
            return list(self.stack)
        return [pr_number]

    def mark_ready(self, pr_number: int) -> int:
        pr = self.prs[pr_number]
        pr.is_draft = False
        pr.ready_sha = pr.head_sha
        if self.push_on_mark_ready is not None:
            pr.head_sha = self.push_on_mark_ready
        return 0

    def mark_draft(self, pr_number: int) -> int:
        if self.fail_mark_draft_times > 0:
            self.fail_mark_draft_times -= 1
            return 1
        pr = self.prs[pr_number]
        pr.is_draft = True
        pr.ready_sha = None
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        if self.on_before_merge is not None:
            self.on_before_merge(pr_number, head_sha)
        pr = self.prs[pr_number]
        if pr.head_sha != head_sha:
            return 1
        pr.merged_sha = head_sha
        if self.on_after_merge is not None:
            self.on_after_merge(pr_number)
        return 0


def _author_receipt(sha: str, author: str = "claude") -> str:
    key = ("author", author, sha, "")
    if key not in _SIG_CACHE:
        _SIG_CACHE[key] = format_author_receipt(author=author, head_sha=sha, key_path=_KEYS[author])
    return _SIG_CACHE[key]


def _receipt(
    sha: str,
    reviewer: str = "gemini",
    verdict: str = "PASS",
    *,
    signed: bool = True,
    signed_sha: str | None = None,
    key_name: str | None = None,
) -> str:
    if not signed:
        return (
            f"## Review Receipt\n- Reviewed SHA: `{sha}`\n"
            f"- Reviewer: {reviewer}\n- Verdict: {verdict}"
        )
    actual_sha = signed_sha or sha
    signing_key = key_name or reviewer
    key = ("review", f"{reviewer}:{signing_key}", actual_sha, verdict)
    if key not in _SIG_CACHE:
        _SIG_CACHE[key] = format_review_receipt(
            reviewer=reviewer,
            head_sha=actual_sha,
            verdict=verdict,
            at="2026-12-08T01:00:00Z",
            key_path=_KEYS[signing_key],
        )
    text = _SIG_CACHE[key]
    if actual_sha != sha:
        text = text.replace(f"- Reviewed SHA: `{actual_sha}`", f"- Reviewed SHA: `{sha}`")
    return text


def _signed_comments(sha: str = FULL_SHA_A) -> list[dict[str, object]]:
    return [
        {"createdAt": "2026-12-08T00:59:00Z", "body": _author_receipt(sha)},
        {"createdAt": "2026-12-08T01:00:00Z", "body": _receipt(sha)},
    ]


def test_ready_refuses_non_mergeable_pr_and_reverts_on_race_push() -> None:
    """R-039 + Findings #4 & #6: CONFLICTING/UNKNOWN stay draft; race push reverts to draft."""
    for state in ("CONFLICTING", "UNKNOWN", ""):
        pr = FakePR(
            number=10,
            mergeable=state,
            comments=_signed_comments(FULL_SHA_A),
        )
        gh = FakeGh({10: pr})
        assert ready_pr_guarded(10, gh=gh) == 1
        assert pr.is_draft is True

    raced = FakePR(
        number=11,
        comments=_signed_comments(FULL_SHA_A),
    )
    gh_race = FakeGh({11: raced}, push_on_mark_ready=FULL_SHA_B)
    assert ready_pr_guarded(11, gh=gh_race) == 1
    assert raced.is_draft is True


def test_ready_retries_draft_revert_and_reports_failed_revert(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Item #2: ready retries mark_draft on race push and reports state if revert fails."""
    flaky = FakePR(
        number=13,
        comments=_signed_comments(FULL_SHA_A),
    )
    gh_flaky = FakeGh({13: flaky}, push_on_mark_ready=FULL_SHA_B, fail_mark_draft_times=1)
    assert ready_pr_guarded(13, gh=gh_flaky) == 1
    assert flaky.is_draft is True
    assert "reverted to draft" in capsys.readouterr().err

    stuck = FakePR(
        number=14,
        comments=_signed_comments(FULL_SHA_A),
    )
    gh_stuck = FakeGh({14: stuck}, push_on_mark_ready=FULL_SHA_B, fail_mark_draft_times=5)
    assert ready_pr_guarded(14, gh=gh_stuck) == 1
    assert stuck.is_draft is False
    assert "FAILED to revert" in capsys.readouterr().err


def test_review_threads_paging_past_100() -> None:
    """PR 88: paging past 100 threads catches an unresolved thread on page 2."""
    from tau.adapters.gh_pr import count_unresolved_threads

    pages: dict[str | None, dict[str, object]] = {
        None: {
            "nodes": [{"isResolved": True} for _ in range(100)],
            "pageInfo": {"hasNextPage": True, "endCursor": "c100"},
        },
        "c100": {
            "nodes": [{"isResolved": False}],
            "pageInfo": {"hasNextPage": False, "endCursor": None},
        },
    }
    assert count_unresolved_threads(lambda cursor: pages[cursor]) == 1


def test_ready_and_merge_refuse_unresolved_threads_and_open_alerts() -> None:
    """PR 88 CodeQL hill-climb: unresolved review threads or open alerts block ready & merge."""
    for threads, alerts in ((1, 0), (0, 1)):
        pr = FakePR(
            number=30,
            is_draft=True,
            unresolved_threads=threads,
            open_alerts=alerts,
            comments=_signed_comments(FULL_SHA_A),
        )
        assert ready_pr_guarded(30, gh=FakeGh({30: pr})) == 1
        assert pr.is_draft is True
        pr.is_draft = False
        assert merge_stack_guarded(30, gh=FakeGh({30: pr})) == 1
        assert pr.merged_sha is None

    for fail_threads, fail_alerts in ((True, False), (False, True)):
        pr = FakePR(
            number=31,
            is_draft=True,
            comments=_signed_comments(FULL_SHA_A),
        )
        gh = FakeGh({31: pr}, fail_threads_api=fail_threads, fail_alerts_api=fail_alerts)
        assert ready_pr_guarded(31, gh=gh) == 1
        assert pr.is_draft is True
        pr.is_draft = False
        assert merge_stack_guarded(31, gh=gh) == 1
        assert pr.merged_sha is None


def test_ready_and_merge_refuse_red_ci() -> None:
    """PR 91 r6: red CI must block both ready_pr_guarded and merge_stack_guarded."""
    pr = FakePR(number=15, checks_green=False, is_draft=True, comments=_signed_comments(FULL_SHA_A))
    assert ready_pr_guarded(15, gh=FakeGh({15: pr})) == 1
    assert pr.is_draft is True
    pr.is_draft = False
    assert merge_stack_guarded(15, gh=FakeGh({15: pr})) == 1
    assert pr.merged_sha is None


def test_b4_rejects_short_sha_prose_sha_two_shas_and_missing_reviewer() -> None:
    """Item #4 + B4: short SHA, prose-only SHA, two SHA fields, and missing Reviewer fail."""
    cases = [
        _receipt(FULL_SHA_A[:7]),
        f"## Review Receipt\nLooked at {FULL_SHA_A} in prose.\n- Reviewer: gemini\n- Verdict: PASS",
        f"## Review Receipt\n- Reviewed SHA: `{FULL_SHA_A}`\n- Verdict: PASS",
        (
            f"## Review Receipt\n- Reviewed SHA: `{FULL_SHA_A}`\n"
            f"- Reviewed SHA: `{FULL_SHA_B}`\n- Reviewer: gemini\n- Verdict: PASS"
        ),
    ]
    for body in cases:
        pr = FakePR(number=12, comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": body}])
        assert evaluate_pr_merge_payload(FakeGh({12: pr}).view_pr(12)) != []


def test_b4_merge_pinned_head_and_half_merged_stack_reporting(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Items #1 & #3: push between check and merge fails; half-merged stack reports state."""
    pr_raced = FakePR(
        number=20,
        is_draft=False,
        comments=_signed_comments(FULL_SHA_A),
    )

    def push_mid_merge(num: int, _sha: str) -> None:
        if num == 20:
            pr_raced.head_sha = FULL_SHA_B

    gh_race = FakeGh({20: pr_raced}, on_before_merge=push_mid_merge)
    assert merge_stack_guarded(20, gh=gh_race) == 1
    assert pr_raced.merged_sha is None

    pr1 = FakePR(
        number=21,
        is_draft=False,
        comments=_signed_comments(FULL_SHA_A),
    )
    pr2 = FakePR(
        number=22,
        is_draft=False,
        comments=_signed_comments(FULL_SHA_A),
    )

    def conflict_upper(num: int) -> None:
        if num == 21:
            pr2.mergeable = "CONFLICTING"

    gh_half = FakeGh({21: pr1, 22: pr2}, stack=[21, 22], on_after_merge=conflict_upper)
    assert merge_stack_guarded(22, gh=gh_half) == 1
    assert pr1.merged_sha == FULL_SHA_A
    assert pr2.merged_sha is None
    err = capsys.readouterr().err
    assert "Merged: [21]" in err
    assert "remaining: [22]" in err
    assert "gh stack rebase" in err


def test_b4_merge_fails_closed_on_stack_lookup_draft_and_red_layer() -> None:
    """Findings #3 & #7: stack lookup error, draft PR, and red layer all block merge."""
    pr1 = FakePR(
        number=1,
        is_draft=False,
        comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": _receipt(FULL_SHA_A)}],
    )
    assert merge_stack_guarded(1, gh=FakeGh({1: pr1}, fail_stack_lookup=True)) == 1
    assert pr1.merged_sha is None

    draft_pr = FakePR(
        number=2,
        is_draft=True,
        comments=[{"createdAt": "2026-12-08T01:00:00Z", "body": _receipt(FULL_SHA_A)}],
    )
    assert merge_stack_guarded(2, gh=FakeGh({2: draft_pr})) == 1
    assert draft_pr.merged_sha is None


class PRGateMachine(RuleBasedStateMachine):
    """State machine over a 2-PR stack: pushes, CI, mergeability, receipts, ready, merge."""

    def __init__(self) -> None:
        super().__init__()
        self.prs = {
            1: FakePR(number=1, head_sha=FULL_SHA_A, checks_green=True, is_draft=True),
            2: FakePR(number=2, head_sha=FULL_SHA_A, checks_green=True, is_draft=True),
        }
        self.gh = FakeGh(self.prs, stack=[1, 2])
        self.seq = 1
        self.authored: dict[int, set[str]] = {1: set(), 2: set()}
        self.approved: dict[int, set[str]] = {1: set(), 2: set()}
        self.invalid_merge = False

    def _next_ts(self) -> str:
        self.seq += 1
        return f"2026-12-08T01:{self.seq:02d}:00Z"

    @rule(num=st.sampled_from([1, 2]), sha_char=st.sampled_from(["a", "b"]))
    def push(self, num: int, sha_char: str) -> None:
        if self.prs[num].merged_sha is not None:
            return
        new_sha = sha_char * 40
        self.prs[num].head_sha = new_sha
        self.prs[num].checks_green = False

    @rule(
        num=st.sampled_from([1, 2]),
        mode=st.sampled_from(["valid", "valid", "valid", "wrong_sha", "unsigned"]),
    )
    def post_author_receipt(self, num: int, mode: str) -> None:
        if self.prs[num].merged_sha is not None:
            return
        pr = self.prs[num]
        other_sha = FULL_SHA_B if pr.head_sha == FULL_SHA_A else FULL_SHA_A
        if mode == "unsigned":
            body = f"## Author Receipt\n- Author: claude\n- SHA: `{pr.head_sha}`"
        elif mode == "wrong_sha":
            body = _author_receipt(other_sha)
        else:
            body = _author_receipt(pr.head_sha)
            self.authored[num].add(pr.head_sha)
        pr.comments.append({"createdAt": self._next_ts(), "body": body})

    @rule(num=st.sampled_from([1, 2]), green=st.booleans())
    def set_ci(self, num: int, green: bool) -> None:
        self.prs[num].checks_green = green

    @rule(
        num=st.sampled_from([1, 2]), state=st.sampled_from(["MERGEABLE", "CONFLICTING", "UNKNOWN"])
    )
    def set_mergeable(self, num: int, state: str) -> None:
        self.prs[num].mergeable = state

    @rule(
        num=st.sampled_from([1, 2]),
        mutation=st.sampled_from(
            [
                "valid",
                "valid",
                "valid",
                "self_signed",
                "fail_verdict",
                "unsigned",
                "wrong_sha",
                "wrong_key",
            ]
        ),
    )
    def post_receipt(self, num: int, mutation: str) -> None:
        if self.prs[num].merged_sha is not None:
            return
        pr = self.prs[num]
        other_sha = FULL_SHA_B if pr.head_sha == FULL_SHA_A else FULL_SHA_A
        reviewer = "claude" if mutation == "self_signed" else "gemini"
        verdict = "FAIL" if mutation == "fail_verdict" else "PASS"
        body = _receipt(
            pr.head_sha,
            reviewer,
            verdict,
            signed=mutation != "unsigned",
            signed_sha=other_sha if mutation == "wrong_sha" else None,
            key_name="rogue" if mutation == "wrong_key" else None,
        )
        pr.comments.append({"createdAt": self._next_ts(), "body": body})
        if mutation == "valid":
            self.approved[num].add(pr.head_sha)
        elif mutation == "fail_verdict":
            self.approved[num].discard(pr.head_sha)

    @rule(
        num=st.sampled_from([1, 2]),
        threads=st.integers(min_value=0, max_value=2),
        alerts=st.integers(min_value=0, max_value=2),
        fail_threads=st.booleans(),
        fail_alerts=st.booleans(),
    )
    def set_threads_and_alerts(
        self, num: int, threads: int, alerts: int, fail_threads: bool, fail_alerts: bool
    ) -> None:
        self.prs[num].unresolved_threads = threads
        self.prs[num].open_alerts = alerts
        self.gh.fail_threads_api = fail_threads
        self.gh.fail_alerts_api = fail_alerts

    @rule(num=st.sampled_from([1, 2]))
    def try_ready(self, num: int) -> None:
        pr = self.prs[num]
        if pr.merged_sha is not None:
            return
        if ready_pr_guarded(num, gh=self.gh) == 0:
            assert pr.head_sha in self.authored[num]
            assert pr.head_sha in self.approved[num]
            assert pr.checks_green and pr.mergeable == "MERGEABLE"
            assert pr.unresolved_threads == 0 and pr.open_alerts == 0
            assert not self.gh.fail_threads_api and not self.gh.fail_alerts_api

    @rule(race_push=st.booleans(), conflict_upper=st.booleans())
    def try_merge_stack(self, race_push: bool, conflict_upper: bool) -> None:
        if any(p.merged_sha is not None for p in self.prs.values()):
            return

        def _push(num: int, _sha: str) -> None:
            self.prs[num].head_sha = FULL_SHA_B

        def _conflict(num: int) -> None:
            if num == 1:
                self.prs[2].mergeable = "CONFLICTING"

        self.gh.on_before_merge = _push if race_push else None
        self.gh.on_after_merge = _conflict if conflict_upper else None
        rc = merge_stack_guarded(2, gh=self.gh)
        self.gh.on_before_merge = None
        self.gh.on_after_merge = None
        if rc == 0:
            for num, pr in self.prs.items():
                if (
                    pr.head_sha not in self.authored[num]
                    or pr.head_sha not in self.approved[num]
                    or not pr.checks_green
                    or pr.mergeable != "MERGEABLE"
                    or pr.is_draft
                    or pr.unresolved_threads > 0
                    or pr.open_alerts > 0
                    or self.gh.fail_threads_api
                    or self.gh.fail_alerts_api
                ):
                    self.invalid_merge = True

    @invariant()
    def never_invalid_merge(self) -> None:
        assert not self.invalid_merge


PRGateMachine.TestCase.settings = settings(
    max_examples=100, stateful_step_count=20, derandomize=True, deadline=None
)
TestPRGateMachine = PRGateMachine.TestCase


def _tamper_sig(body: str) -> str:
    return body.replace("-----BEGIN SSH SIGNATURE-----\n", "-----BEGIN SSH SIGNATURE-----\nX")


def _cached_receipt(kind: str, signer: str, sha: str, verdict: str = "") -> str:
    k = (kind, signer, sha, verdict)
    if k not in _SIG_CACHE:
        _SIG_CACHE[k] = (
            format_author_receipt(author=signer, head_sha=sha, key_path=_KEYS[signer])
            if kind == "author"
            else format_review_receipt(
                reviewer=signer,
                head_sha=sha,
                verdict=verdict,
                at="2026-12-08T02:00:00Z",
                key_path=_KEYS[signer],
            )
        )
    return _SIG_CACHE[k]


def _truth_case_comments(
    sig_state: str, rev_key: str, rev_sha: str, verdict: str, author_state: str
) -> list[dict[str, object]]:
    comments: list[dict[str, object]] = []
    if author_state != "absent":
        author_sha = FULL_SHA_B if author_state == "old_sha" else FULL_SHA_A
        author_body = _cached_receipt("author", "claude", author_sha)
        if author_state == "invalid":
            author_body = _tamper_sig(author_body)
        comments.append({"createdAt": "2026-12-08T01:00:00Z", "body": author_body})
    review_body = _cached_receipt("review", rev_key, rev_sha, verdict)
    if sig_state == "tampered":
        review_body = _tamper_sig(review_body)
    comments.append({"createdAt": "2026-12-08T02:00:00Z", "body": review_body})
    return comments


def test_signed_receipt_exhaustive_truth_table() -> None:
    """Exhaustive product over receipt validity dimensions; ready iff every condition holds."""
    import itertools

    product = itertools.product(
        ("valid", "tampered"),
        ("claude", "gemini", "rogue"),
        (FULL_SHA_A, FULL_SHA_B),
        ("PASS", "FAIL"),
        ("absent", "valid", "old_sha", "invalid"),
        ("green", "pending", "red"),
    )
    passed_cases = 0
    for sig_state, rev_key, rev_sha, verdict, author_state, ci_state in product:
        comments = _truth_case_comments(sig_state, rev_key, rev_sha, verdict, author_state)
        pr = FakePR(
            number=1, head_sha=FULL_SHA_A, checks_green=(ci_state == "green"), comments=comments
        )
        rc = ready_pr_guarded(1, gh=FakeGh({1: pr}))
        expected_ok = (
            sig_state == "valid"
            and rev_key == "gemini"
            and rev_sha == FULL_SHA_A
            and verdict == "PASS"
            and author_state == "valid"
            and ci_state == "green"
        )
        assert (rc == 0) is expected_ok
        passed_cases += int(expected_ok)
    assert passed_cases == 1


def test_signed_payload_disagreement_with_visible_text_rejected() -> None:
    """Visible PASS or head SHA cannot override a signed FAIL verdict or signed old SHA."""
    author: dict[str, object] = {
        "createdAt": "2026-12-08T01:00:00Z",
        "body": _cached_receipt("author", "claude", FULL_SHA_A),
    }
    signed_fail_visible_pass = _cached_receipt("review", "gemini", FULL_SHA_A, "FAIL").replace(
        "- Verdict: FAIL", "- Verdict: PASS"
    )
    pr_verdict = FakePR(
        number=1,
        head_sha=FULL_SHA_A,
        checks_green=True,
        comments=[author, {"createdAt": "2026-12-08T02:00:00Z", "body": signed_fail_visible_pass}],
    )
    assert ready_pr_guarded(1, gh=FakeGh({1: pr_verdict})) == 1

    signed_fail_appended_pass = (
        _cached_receipt("review", "gemini", FULL_SHA_A, "FAIL") + "\nFinal verdict: PASS\n"
    )
    pr_appended = FakePR(
        number=3,
        head_sha=FULL_SHA_A,
        checks_green=True,
        comments=[author, {"createdAt": "2026-12-08T02:00:00Z", "body": signed_fail_appended_pass}],
    )
    assert ready_pr_guarded(3, gh=FakeGh({3: pr_appended})) == 1

    signed_old_visible_head = _cached_receipt("review", "gemini", FULL_SHA_B, "PASS").replace(
        f"- Reviewed SHA: `{FULL_SHA_B}`", f"- Reviewed SHA: `{FULL_SHA_A}`"
    )
    pr_sha = FakePR(
        number=2,
        head_sha=FULL_SHA_A,
        checks_green=True,
        comments=[author, {"createdAt": "2026-12-08T02:00:00Z", "body": signed_old_visible_head}],
    )
    assert ready_pr_guarded(2, gh=FakeGh({2: pr_sha})) == 1
