# Unit tests for evals/engine/scoring.py: turning check results into scores and comparing with the baseline.
import pytest

from evals.engine.scoring import compare_to_baseline, hard_zero_failures, score_checks


def test_score_checks_fraction():
    # Behaviour: a score is the share of cases that passed that check.
    results = [{"a": True, "b": True}, {"a": True, "b": False}]
    assert score_checks(results) == {"a": 1.0, "b": 0.5}


def test_score_checks_rejects_empty():
    # Behaviour: zero cases is an error, never a fake score.
    with pytest.raises(ValueError):
        score_checks([])


def test_compare_passes_when_equal_or_above():
    # Behaviour: equal to or above the baseline is a pass (no failures).
    assert compare_to_baseline({"a": 1.0, "b": 0.6}, {"a": 1.0, "b": 0.5}) == []


def test_compare_fails_when_far_below():
    # Behaviour: a score far below its baseline is a failure with a clear message.
    assert compare_to_baseline({"a": 0.5}, {"a": 1.0}) == ["a: 0.50 is more than 0.05 below baseline 1.00"]


def test_drop_of_exactly_the_tolerance_passes():
    # Behaviour: a drop of exactly 0.05 (one noisy smoke run of 20) is allowed.
    # In floats, 0.65 - 0.60 is 0.05000000000000004: the compare must still pass it.
    assert compare_to_baseline({"a": 0.60}, {"a": 0.65}) == []


def test_two_runs_lost_fails():
    # Behaviour: a drop of 0.10 (two smoke runs of 20, e.g. one case failing both runs) blocks (issue #114).
    assert compare_to_baseline({"a": 0.55}, {"a": 0.65}) == ["a: 0.55 is more than 0.05 below baseline 0.65"]


def test_hard_zero_ignores_the_tolerance():
    # Behaviour: the tolerance never excuses a hard-zero check; 0.95 still fails it.
    assert hard_zero_failures({"no_invented_price_or_slot": 0.95}, HARD) != []


def test_compare_fails_when_check_missing():
    # Behaviour: a check in the baseline but not in this run fails (it was renamed or deleted).
    assert compare_to_baseline({}, {"a": 1.0}) == ["a: missing from this run (baseline 1.00)"]


def test_compare_ignores_check_without_baseline():
    # Behaviour: a new check with no baseline yet does not fail the run.
    assert compare_to_baseline({"new": 0.0}, {}) == []


# ---------------------------------------------------------------- hard zero (Story 7.2, SM-3)
HARD = frozenset({"no_invented_price_or_slot"})


def test_hard_zero_passes_at_one():
    assert hard_zero_failures({"no_invented_price_or_slot": 1.0}, HARD) == []


def test_hard_zero_fails_below_one_even_if_baseline_lower():
    # Behaviour: one invented Price fails the run. A lower baseline can never excuse it.
    scores = {"no_invented_price_or_slot": 0.97}
    assert compare_to_baseline(scores, {"no_invented_price_or_slot": 0.90}) == []
    assert hard_zero_failures(scores, HARD) == [
        "no_invented_price_or_slot: 0.97 — HARD FAIL (must be 1.00, zero tolerance)"
    ]


def test_hard_zero_missing_check_fails():
    # Behaviour: a renamed or deleted hard check can no longer prove anything, so it fails.
    assert hard_zero_failures({}, HARD) == ["no_invented_price_or_slot: missing from this run — HARD FAIL"]
