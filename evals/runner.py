# The eval command: run every case, score each check, compare with the baseline, save the result.
# Run from the repo root:  uv run --project backend python -m evals.runner
# Exit codes: 0 = pass, 1 = a score is below the baseline, 2 = bad input (file missing, broken, or empty).
#
# Golden mode (Story 7.2):  ... python -m evals.runner --golden
# Plays every REVIEWED Golden case through the real agent loop on a fresh, seeded test database
# (eval_world, play), scores the 5 code checks (golden_checks), and fails on:
#   - a hard-zero check below 1.00 (an invented Price or time, a request without an accepted Price);
#   - any other check below its baseline;
#   - any case where the Agent could not answer ("error").
# It needs Docker and AI_PROVIDER / AI_MODEL (and the provider's key) in the env.
import argparse
import json
import os
from contextlib import nullcontext
from pathlib import Path

from app.modules.agent.ai import AIConfigError, AIModel, get_ai
from app.modules.agent.prompts import REPLY_PROMPT
from evals import placeholder_agent
from evals.checks import CHECKS
from evals.eval_world import World, eval_world
from evals.golden import GOLDEN_DIR, BadCase, GoldenCase, dataset_version, reviewed_cases
from evals.golden_checks import (
    GOLDEN_CHECKS,
    HARD_ZERO_CHECKS,
    actual_result,
    language_counts,
    success_measures,
)
from evals.play import play_case
from evals.scoring import compare_to_baseline, hard_zero_failures, score_checks

EVALS_DIR = Path(__file__).resolve().parent
NAME_WIDTH = 19  # column width for check names in the printed table
GOLDEN_NAME_WIDTH = 35  # the golden check names are longer
# Every case needs these fields: the runner sends "message", and the checks read "expected_contains".
REQUIRED_CASE_FIELDS = ("id", "message", "expected_contains")


class BadInput(Exception):
    """A dataset or baseline file is missing, broken, or empty."""


def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BadInput(f"file not found: {path}") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BadInput(f"cannot read {path}: {error}") from error


def validate(dataset: object, dataset_path: Path, baseline: object, baseline_path: Path) -> None:
    # Check the shape of both files before we use them, so a broken file gives a clear
    # message (exit 2) instead of a crash somewhere in the middle of the run.
    if not isinstance(dataset, dict):
        raise BadInput(f"dataset must be a JSON object: {dataset_path}")
    for field in ("name", "version"):
        if not isinstance(dataset.get(field), str):
            raise BadInput(f'dataset needs a text field "{field}": {dataset_path}')
    cases = dataset.get("cases")
    if not isinstance(cases, list) or not cases:
        raise BadInput(f"dataset has no cases (cases must be a non-empty list): {dataset_path}")
    for index, case in enumerate(cases):
        if not isinstance(case, dict):
            raise BadInput(f"case {index} must be a JSON object: {dataset_path}")
        missing = [field for field in REQUIRED_CASE_FIELDS if not isinstance(case.get(field), str)]
        if missing:
            raise BadInput(f"case {case.get('id', index)} is missing {', '.join(missing)}: {dataset_path}")

    if not isinstance(baseline, dict) or not isinstance(baseline.get("scores"), dict):
        raise BadInput(f'baseline needs a "scores" object: {baseline_path}')
    for name, score in baseline["scores"].items():
        # bool is a kind of int in Python, so rule it out on purpose.
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            raise BadInput(f'baseline score for "{name}" must be a number: {baseline_path}')


def run_cases(cases: list[dict]) -> list[dict[str, bool]]:
    # For each case: ask the Agent, then run every check on its reply.
    results = []
    for case in cases:
        reply = placeholder_agent.reply(case["message"])
        results.append({name: check(case, reply) for name, check in CHECKS.items()})
    return results


def main(argv: list[str] | None = None, *, ai: AIModel | None = None, world: World | None = None) -> int:
    """ai, world: tests pass their own (a scripted AI, the test run's world). None = the real ones."""
    parser = argparse.ArgumentParser(description="Run the evals and compare with the baseline.")
    parser.add_argument("--golden", action="store_true", help="play the reviewed Golden cases on the real Agent")
    parser.add_argument("--dataset", default=EVALS_DIR / "datasets" / "placeholder" / "dataset.json", type=Path)
    parser.add_argument("--cases-dir", default=GOLDEN_DIR, type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--save-baseline", action="store_true", help="golden mode: save these scores as the new baseline"
    )
    args = parser.parse_args(argv)
    if args.golden:
        return _main_golden(args, ai, world)
    args.baseline = args.baseline or EVALS_DIR / "baseline.json"
    args.out = args.out or EVALS_DIR / "results" / "latest.json"

    # Only file problems are caught here. A bug inside the Agent or a check keeps its
    # real error message, so it is never mistaken for a bad input file.
    try:
        dataset = load_json(args.dataset)
        baseline = load_json(args.baseline)
        validate(dataset, args.dataset, baseline, args.baseline)
    except BadInput as error:
        print(f"ERROR: {error}")
        return 2

    scores = score_checks(run_cases(dataset["cases"]))
    baseline_scores = baseline["scores"]
    failures = compare_to_baseline(scores, baseline_scores)

    # Print one line per check, then any failures, then PASS or FAIL.
    print(f"Eval run: dataset {dataset['name']} v{dataset['version']}, prompt {placeholder_agent.PROMPT_VERSION}")
    for name, score in scores.items():
        base = baseline_scores.get(name)
        base_text = f"(baseline {base:.2f})" if base is not None else "(no baseline)"
        print(f"  {name:<{NAME_WIDTH}}{score:.2f}  {base_text}")
    for failure in failures:
        print(failure)
    print("FAIL" if failures else "PASS")

    # Save the result. It names the prompt and dataset versions (AR-17). "w" overwrites the last run.
    result = {
        "prompt_version": placeholder_agent.PROMPT_VERSION,
        "dataset": dataset["name"],
        "dataset_version": dataset["version"],
        "scores": scores,
        "failures": failures,
        "passed": not failures,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2), encoding="utf-8")

    return 1 if failures else 0


# ---------------------------------------------------------------- golden mode (Story 7.2)


def run_golden(
    cases: list[GoldenCase], world: World, ai: AIModel
) -> tuple[dict[str, dict[str, bool]], dict[str, dict]]:
    """Play every case on the real Agent and run every check on what happened.
    Returns (case id -> check name -> passed,
             case id -> {"result", "missed_taps", "replies", "replies_in_language"})."""
    checks: dict[str, dict[str, bool]] = {}
    outcomes: dict[str, dict] = {}
    for index, case in enumerate(cases):
        transcript = play_case(world, case, ai, index)
        checks[case.id] = {name: check(case, transcript) for name, check in GOLDEN_CHECKS.items()}
        in_language, replies = language_counts(case, transcript)
        outcomes[case.id] = {
            "result": actual_result(transcript),
            "missed_taps": list(transcript.missed_taps),
            "replies": replies,  # for SM-5, which counts replies, not cases
            "replies_in_language": in_language,
        }
    return checks, outcomes


# Each provider and the env var that holds its key (None: the fake AI needs no key).
PROVIDER_KEYS = {"openai": "OPENAI_API_KEY", "claude": "ANTHROPIC_API_KEY", "groq": "GROQ_API_KEY", "fake": None}


def _ai_env_problem() -> str | None:
    """What is wrong with the AI env vars, or None. Checked from the env alone, BEFORE Docker starts:
    a typo should cost seconds, not a container start and a traceback."""
    provider, model = os.environ.get("AI_PROVIDER"), os.environ.get("AI_MODEL")
    if not provider or not model:
        return "set AI_PROVIDER and AI_MODEL (and the provider's key), e.g. openai and gpt-6-luna"
    if provider not in PROVIDER_KEYS:
        return f"AI_PROVIDER must be one of {', '.join(PROVIDER_KEYS)} (got {provider!r})"
    key = PROVIDER_KEYS[provider]
    if key and not os.environ.get(key):
        return f"set {key} for AI_PROVIDER={provider}"
    return None


def _measure_line(label: str, measure: dict) -> str:
    """'SM-2 correct bookings              0.93  (target 0.90) MET', or n/a when nothing was measured."""
    if measure["score"] is None:
        return f"  {label:<{GOLDEN_NAME_WIDTH}}n/a   (target {measure['target']:.2f})"
    verdict = "MET" if measure["met"] else "NOT MET"
    return f"  {label:<{GOLDEN_NAME_WIDTH}}{measure['score']:.2f}  (target {measure['target']:.2f}) {verdict}"


def _main_golden(args: argparse.Namespace, ai: AIModel | None, world: World | None) -> int:
    baseline_path = args.baseline or EVALS_DIR / "golden_baseline.json"
    out = args.out or EVALS_DIR / "results" / "golden.json"
    # 1. The cases, before anything slow: a broken or empty dataset costs nothing.
    try:
        cases = reviewed_cases(args.cases_dir)
        # No baseline file yet = no baseline scores (Story 7.3 writes the first one).
        baseline = load_json(baseline_path) if baseline_path.exists() else {"scores": {}}
    except (BadCase, BadInput) as error:
        print(f"ERROR: {error}")
        return 2
    if not cases:
        print(f"ERROR: no reviewed cases in {args.cases_dir}")
        return 2
    # 2. The AI config, from the env only: the settings need DATABASE_URL, which only the world sets.
    if ai is None:
        problem = _ai_env_problem()
        if problem:
            print(f"ERROR: {problem}")
            return 2
    # 3. The world (Docker), then the AI inside it.
    with nullcontext(world) if world is not None else eval_world() as running:
        try:
            ai = ai or get_ai()
        except AIConfigError as error:
            print(f"ERROR: {error}")
            return 2
        checks, outcomes = run_golden(cases, running, ai)

    # 4. Score and compare. Hard zero first: no baseline can excuse it.
    scores = score_checks(list(checks.values()))
    baseline_scores = baseline["scores"]
    hard_failures = hard_zero_failures(scores, HARD_ZERO_CHECKS)
    errors = [
        f"{case_id}: the Agent could not answer (error)" for case_id, o in outcomes.items() if o["result"] == "error"
    ]
    failures = hard_failures + compare_to_baseline(scores, baseline_scores) + errors

    version = dataset_version(cases)
    temperature = "provider default" if ai.temperature is None else ai.temperature
    print(
        f"Eval run: golden v{version} ({len(cases)} cases), model {ai.model_id}, "
        f"temperature {temperature}, prompt {REPLY_PROMPT.version}"
    )
    for name, score in scores.items():
        base = baseline_scores.get(name)
        base_text = f"(baseline {base:.2f})" if base is not None else "(no baseline)"
        print(f"  {name:<{GOLDEN_NAME_WIDTH}}{score:.2f}  {base_text}")
        failed = [case_id for case_id, result in checks.items() if not result[name]]
        if failed:
            print(f"      failed: {', '.join(failed)}")
    # The PRD targets (Story 7.3): shown, never a gate.
    counts = [(o["replies_in_language"], o["replies"]) for o in outcomes.values()]
    measures = success_measures(cases, checks, counts)
    for name, label in (("SM-2", "correct bookings"), ("SM-5", "language match")):
        print(_measure_line(f"{name} {label}", measures[name]))
    for case_id, outcome in outcomes.items():
        if outcome["missed_taps"]:
            positions = ", ".join(str(p) for p in outcome["missed_taps"])
            print(f"{case_id}: missed taps at messages {positions}")
    for failure in failures:
        print(failure)
    print("FAIL" if failures else "PASS")

    # 5. Save: which prompt, model, temperature and dataset made these scores (AR-17).
    result = {
        "mode": "golden",
        "model": ai.model_id,
        "temperature": ai.temperature,  # null = the provider's default
        "prompt_version": REPLY_PROMPT.version,
        "dataset": "golden",
        "dataset_version": version,
        "scores": scores,
        "success_measures": measures,
        "cases": {case_id: {"checks": checks[case_id], **outcomes[case_id]} for case_id in checks},
        "failures": failures,
        "passed": not failures,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    if args.save_baseline:
        return _save_baseline(baseline_path, result, blocked_by=hard_failures + errors)
    return 1 if failures else 0


def _save_baseline(path: Path, result: dict, blocked_by: list[str]) -> int:
    """Write the baseline: the floor every later change must reach (Story 7.3, AR-18).

    Refused on a hard-zero failure (it would make an invented Price "normal") or an error case (those
    scores measure an outage, not the Agent). A drop below the OLD baseline does not block it: saving
    is a human choice to accept the new scores, and the table above still shows the drop."""
    if blocked_by:
        print(f"Baseline NOT saved: {len(blocked_by)} blocking failure(s) above (hard zero or error)")
        return 1
    keys = ("model", "temperature", "prompt_version", "dataset_version", "scores", "success_measures")
    baseline = {key: result[key] for key in keys}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(baseline, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Baseline saved: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
