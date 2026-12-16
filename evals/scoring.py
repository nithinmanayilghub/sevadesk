# Scoring: turns pass/fail check results into scores, and compares the scores with the baseline.

# How far a score may drop below its baseline before it blocks the merge (Story 7.4, AD-17, AR-24).
# The AI does not answer the same way every run, so a small drop is often noise, not a worse Agent.
# One run is worth 0.05 in the smoke set (10 cases x 2 runs = 20 runs); one case is 0.033 in the
# full set (30 cases). 0.15 lets THREE noisy smoke runs slip; four (0.20) block.
# Why not 0.05 (the first choice): on unchanged code, correct_result_and_service scored 0.50-0.75
# across 7 runs. The cause is one Agent bug (a Service the Customer names is often not saved), which
# hits some runs and not others. Fix that bug, re-save the baseline, then lower this back to 0.05
# (user decision 2026-12-16). Hard-zero checks never get this tolerance (hard_zero_failures).
TOLERANCE = 0.15


def score_checks(case_results: list[dict[str, bool]]) -> dict[str, float]:
    """Return check name -> share of cases that passed it (0.0 to 1.0).

    Each item in case_results is one case: {check name: passed?}.
    """
    if not case_results:
        # A score from zero cases would be meaningless, so stop here.
        raise ValueError("no cases")

    passed_counts: dict[str, int] = {}
    for result in case_results:
        for check_name, passed in result.items():
            passed_counts[check_name] = passed_counts.get(check_name, 0) + (1 if passed else 0)

    total = len(case_results)
    return {name: count / total for name, count in passed_counts.items()}


def compare_to_baseline(scores: dict[str, float], baseline: dict[str, float]) -> list[str]:
    """Return one message per problem. An empty list means the run passed.

    A score fails only when it is MORE than TOLERANCE below its baseline.

    A check that is new (in scores, not in baseline) is not a problem:
    the builder adds it to the baseline on purpose.
    """
    failures = []
    for check_name, base in baseline.items():
        if check_name not in scores:
            # The check was renamed or deleted, so we can no longer prove it holds.
            failures.append(f"{check_name}: missing from this run (baseline {base:.2f})")
        # Round the drop: in floats, 0.90 - 0.80 is not exactly 0.10, and a drop of exactly the
        # tolerance must pass.
        elif round(base - scores[check_name], 6) > TOLERANCE:
            failures.append(
                f"{check_name}: {scores[check_name]:.2f} is more than {TOLERANCE:.2f} below baseline {base:.2f}"
            )
    return failures


def hard_zero_failures(scores: dict[str, float], hard: frozenset[str]) -> list[str]:
    """Return one message per hard-zero check that did not score 1.00 (Story 7.2, SM-3).

    A hard-zero check has ZERO tolerance: one invented Price in one case is a promise the Business
    never made, so it fails the run whatever the baseline says. A hard check missing from the run
    fails too: it was renamed or deleted, so it no longer proves anything.
    """
    failures = []
    for check_name in sorted(hard):
        if check_name not in scores:
            failures.append(f"{check_name}: missing from this run — HARD FAIL")
        elif scores[check_name] < 1.0:
            failures.append(f"{check_name}: {scores[check_name]:.2f} — HARD FAIL (must be 1.00, zero tolerance)")
    return failures
