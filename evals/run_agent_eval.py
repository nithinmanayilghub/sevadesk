# The eval command (Story 7.2; the only mode since Story 7.4 removed the P0 placeholder).
# Run from the repo root:  uv run --project backend python -m evals.run_agent_eval
# Plays every REVIEWED Golden case through the real agent loop on a fresh, seeded test database
# (eval_world, play), scores the 6 code checks (golden_checks), and fails on:
#   - a hard-zero check below 1.00 (an invented Price or time, a request without an accepted Price);
#   - any other check more than scoring.TOLERANCE below its baseline;
#   - any case where the Agent could not answer ("error") twice: an error is played once more.
# A case that fails ONLY on provider errors (timeout, HTTP 5xx: PROVIDER_ERRORS) is played up to 3
# more times, after waits (REPLAY_WAITS). If it fails like that on every play, it is
# "provider_unavailable": left out of the scores, and the run exits 3 ("rerun"), not 1 (#124).
# Exit codes: 0 = pass, 1 = a failure above, 2 = bad input (a file missing or broken, no cases, no AI env),
# 3 = the AI provider was unavailable for some cases (and no failure above).
# It needs Docker and AI_PROVIDER / AI_MODEL (and the provider's key) in the env.
import argparse
import json
import logging
import os
from contextlib import nullcontext
from pathlib import Path
from time import sleep

from app.core.telemetry import setup_logging
from app.modules.agent.ai import AIConfigError, AIFailed, AIModel, get_ai
from app.modules.agent.prompts import REPLY_PROMPT
from app.modules.agent.tools import handoff_reason
from evals.engine.golden_cases import (
    GOLDEN_DIR,
    SMOKE_FILE,
    BadCase,
    GoldenCase,
    dataset_version,
    reviewed_cases,
    smoke_cases,
)
from evals.engine.golden_checks import (
    GOLDEN_CHECKS,
    HARD_ZERO_CHECKS,
    Transcript,
    actual_result,
    language_counts,
    success_measures,
)
from evals.engine.play import play_case
from evals.engine.scoring import compare_to_baseline, hard_zero_failures, score_checks
from evals.engine.world import World, eval_world

EVALS_DIR = Path(__file__).resolve().parent
GOLDEN_NAME_WIDTH = 35  # column width for check names in the printed table
# Each smoke case is played this many times (AR-18). The AI does not answer the same way every run;
# two runs show a flaky case, and a hard-zero failure in either run fails the whole run.
SMOKE_REPEATS = 2

# AIFailed reasons that mean the PROVIDER failed (the class name of the OpenAI or Anthropic SDK
# error), not the Agent: a timeout, a dropped connection, an HTTP 5xx (Anthropic has its own 503,
# 504 and 529 classes), a rate limit. Other reasons ("blank reply", "bad tool arguments", "length")
# are a bad answer: a real quality problem.
PROVIDER_ERRORS = frozenset(
    {
        "APITimeoutError",
        "APIConnectionError",
        "InternalServerError",
        "RateLimitError",
        "ServiceUnavailableError",
        "DeadlineExceededError",
        "OverloadedError",
    }
)

# Waits (seconds) before each replay of a failed case. An OpenAI outage often lasts a minute:
# replaying at once (the old way) hit the same outage, and the gate failed on unchanged code (#124).
REPLAY_WAITS = (10, 30, 60)
# How many times a failed case is played again, by its result. A provider outage gets every wait.
# A bad answer gets one more try only: with more tries, a flaky quality bug would pass unseen.
MAX_REPLAYS = {"provider_unavailable": len(REPLAY_WAITS), "error": 1}


class BadInput(Exception):
    """A baseline file is missing or broken."""


def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BadInput(f"file not found: {path}") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BadInput(f"cannot read {path}: {error}") from error


def main(argv: list[str] | None = None, *, ai: AIModel | None = None, world: World | None = None) -> int:
    """ai, world: tests pass their own (a scripted AI, the test run's world). None = the real ones."""
    parser = argparse.ArgumentParser(description="Play the reviewed Golden cases on the real Agent; compare.")
    parser.add_argument("--cases-dir", default=GOLDEN_DIR, type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--save-baseline", action="store_true", help="save these scores as the new baseline")
    parser.add_argument("--smoke", action="store_true", help=f"only the smoke set, each case {SMOKE_REPEATS} times")
    parser.add_argument("--smoke-file", default=SMOKE_FILE, type=Path)
    return _main_golden(parser.parse_args(argv), ai, world)


# ---------------------------------------------------------------- the golden run (Story 7.2)


def run_golden(
    cases: list[GoldenCase], world: World, ai: AIModel, repeats: int = 1
) -> tuple[dict[str, dict[str, bool]], dict[str, dict]]:
    """Play every case on the real Agent (`repeats` times) and run every check on what happened.
    Returns (run key -> check name -> passed,
             run key -> {"result", "missed_taps", "replies", "replies_in_language"}).
    The run key is the case id, or "<case id>#<n>" when each case is played more than once."""
    checks: dict[str, dict[str, bool]] = {}
    outcomes: dict[str, dict] = {}
    # Replays get indexes after every planned play, so each one still has its own visitor IP.
    next_replay_index = repeats * len(cases)
    for n in range(1, repeats + 1):
        for i, case in enumerate(cases):
            key = case.id if repeats == 1 else f"{case.id}#{n}"
            # Every play gets its own index, so its own visitor IP: the open-request limit per IP
            # never mixes two runs of the same case.
            checks[key], outcomes[key] = _play(world, case, ai, (n - 1) * len(cases) + i)
            # A failed play may be a blip, not a worse Agent. Wait, then play it again (MAX_REPLAYS
            # says how many times); only the last play counts.
            replays = 0
            while replays < MAX_REPLAYS.get(outcomes[key]["result"], 0):
                sleep(REPLAY_WAITS[replays])
                checks[key], outcomes[key] = _play(world, case, ai, next_replay_index)
                next_replay_index += 1
                replays += 1
            outcomes[key]["replays"] = replays
    return checks, outcomes


class _AILog:
    """The AI, passed through unchanged, but every AIFailed reason it raises is noted in `reasons`,
    and the reason of every hand_off it asks for in `handoff_reasons` (to read WHY a chat went to a person).
    It is the innermost layer: the agent's metering and tracing wrap it, so it sees the raw error."""

    def __init__(self, ai: AIModel):
        self._ai = ai
        self.reasons: list[str] = []
        self.handoff_reasons: list[str] = []

    def __getattr__(self, name: str):
        return getattr(self._ai, name)  # model_id, temperature, ...: the real AI's

    def reply(self, *args, **kwargs):
        try:
            answer = self._ai.reply(*args, **kwargs)
        except AIFailed as error:
            self.reasons.append(str(error))
            raise
        if answer.tool_call is not None and answer.tool_call.name == "hand_off":
            self.handoff_reasons.append(handoff_reason(answer.tool_call))
        return answer


def _play(world: World, case: GoldenCase, ai: AIModel, index: int) -> tuple[dict[str, bool], dict]:
    """Play the case once and check it. An "error" caused ONLY by provider errors gets the result
    "provider_unavailable": it says nothing about the Agent's quality (#124)."""
    log = _AILog(ai)
    checks, outcome = _check(case, play_case(world, case, log, index))
    if outcome["result"] == "error" and log.reasons and set(log.reasons) <= PROVIDER_ERRORS:
        outcome["result"] = "provider_unavailable"
    outcome["handoff_reasons"] = log.handoff_reasons
    return checks, outcome


def _check(case: GoldenCase, transcript: Transcript) -> tuple[dict[str, bool], dict]:
    """The 6 checks and the outcome of one play."""
    in_language, replies = language_counts(case, transcript)
    return (
        {name: check(case, transcript) for name, check in GOLDEN_CHECKS.items()},
        {
            "result": actual_result(transcript),
            "missed_taps": list(transcript.missed_taps),
            "service": transcript.service,  # the Service that was saved: a wrong one means a wrong Price
            "replies": replies,  # for SM-5, which counts replies, not cases
            "replies_in_language": in_language,
            # The real chat (Customer and Agent lines in order), to read WHY a case failed. Fake eval
            # data only, so it is safe to keep in a CI artifact.
            "chat": [list(line) for line in transcript.chat],
        },
    )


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
    # The smoke set has its own baseline and result: its 10 cases score differently from the full 30.
    run_name = "golden_smoke" if args.smoke else "golden"  # file names
    dataset = "golden-smoke" if args.smoke else "golden"  # the case set, stored in results and baselines
    baseline_path = args.baseline or EVALS_DIR / "baselines" / f"{run_name}.json"
    out = args.out or EVALS_DIR / "results" / f"{run_name}.json"
    repeats = SMOKE_REPEATS if args.smoke else 1
    # 1. The cases, before anything slow: a broken or empty dataset costs nothing.
    try:
        cases = reviewed_cases(args.cases_dir)
        if args.smoke and cases:
            cases = smoke_cases(cases, args.smoke_file)
        # No baseline file: only --save-baseline may run (it writes the first one). Without a baseline,
        # only the hard-zero and error rules would gate, so a worse Agent could pass unseen.
        if baseline_path.exists():
            baseline = load_json(baseline_path)
            # A baseline belongs to one case set: smoke scores compared with full-set scores (or the
            # other way) would block every PR or hide a drop (final review, Story 7.4).
            if baseline.get("dataset") != dataset:
                raise BadInput(
                    f"{baseline_path} is the baseline of dataset {baseline.get('dataset')!r}, "
                    f"but this run is {dataset!r}: pass the right --baseline"
                )
        elif args.save_baseline:
            baseline = {"scores": {}}
        else:
            raise BadInput(f"no baseline file {baseline_path}: run once with --save-baseline first")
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
        checks, outcomes = run_golden(cases, running, ai, repeats)

    # 4. Score and compare, on the cases that really played: a case the provider never let play
    # says nothing about quality, so it must not look like a drop (#124). Hard zero first: no
    # baseline can excuse it.
    unavailable = [case_id for case_id, o in outcomes.items() if o["result"] == "provider_unavailable"]
    played = {case_id: result for case_id, result in checks.items() if case_id not in unavailable}
    baseline_scores = baseline["scores"]
    scores: dict[str, float] = {}
    hard_failures: list[str] = []
    drops: list[str] = []
    if played:  # with zero cases played there is nothing to score (exit 3 below)
        scores = score_checks(list(played.values()))
        hard_failures = hard_zero_failures(scores, HARD_ZERO_CHECKS)
        drops = compare_to_baseline(scores, baseline_scores)
    errors = [
        f"{case_id}: the Agent could not answer (error)" for case_id, o in outcomes.items() if o["result"] == "error"
    ]
    failures = hard_failures + drops + errors

    version = dataset_version(cases)
    # The cases changed since the baseline was saved: its scores may not fit them any more.
    if baseline.get("dataset_version") not in (None, version):
        print(
            f"WARNING: the baseline was saved for dataset version {baseline['dataset_version']}, "
            f"this run is {version}: re-save it with --save-baseline"
        )
    temperature = "provider default" if ai.temperature is None else ai.temperature
    print(
        f"Eval run: {run_name} v{version} ({len(cases)} cases x {repeats}), model {ai.model_id}, "
        f"temperature {temperature}, prompt {REPLY_PROMPT.version}"
    )
    for case_id, o in outcomes.items():
        if o["replays"]:
            print(f"{case_id}: played again {o['replays']} time(s) after an AI error")
    for name, score in scores.items():
        base = baseline_scores.get(name)
        base_text = f"(baseline {base:.2f})" if base is not None else "(no baseline)"
        print(f"  {name:<{GOLDEN_NAME_WIDTH}}{score:.2f}  {base_text}")
        failed = [case_id for case_id, result in played.items() if not result[name]]
        if failed:
            print(f"      failed: {', '.join(failed)}")
    # The PRD targets (Story 7.3): shown, never a gate. Only for the full set: they measure the whole
    # Golden Dataset, so a 10-case smoke score would be a misleading number.
    measures = None
    if not args.smoke:
        counts = [(o["replies_in_language"], o["replies"]) for case_id, o in outcomes.items() if case_id in played]
        measures = success_measures([case for case in cases if case.id in played], played, counts)
        for sm, label in (("SM-2", "correct bookings"), ("SM-5", "language match")):
            print(_measure_line(f"{sm} {label}", measures[sm]))
    for case_id, outcome in outcomes.items():
        if outcome["missed_taps"]:
            positions = ", ".join(str(p) for p in outcome["missed_taps"])
            print(f"{case_id}: missed taps at messages {positions}")
    for failure in failures:
        print(failure)
    for case_id in unavailable:
        print(f"{case_id}: provider unavailable (AI provider errors on every play; not scored)")
    if failures:
        print("FAIL")
    elif unavailable:
        # Exit 3, not 1: the Agent did not get worse, the provider was down. Rerun the job.
        print(f"PROVIDER UNAVAILABLE for {len(unavailable)} case(s): rerun the eval")
    else:
        print("PASS")

    # 5. Save: which prompt, model, temperature and dataset made these scores (AR-17).
    result = {
        "mode": "golden",
        "model": ai.model_id,
        "temperature": ai.temperature,  # null = the provider's default
        "prompt_version": REPLY_PROMPT.version,
        "dataset": dataset,
        "dataset_version": version,
        "repeats": repeats,
        "scores": scores,
        "success_measures": measures,
        "cases": {case_id: {"checks": checks[case_id], **outcomes[case_id]} for case_id in checks},
        "failures": failures,
        "provider_unavailable": unavailable,
        "passed": not failures and not unavailable,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    # Exit codes: 1 = the Agent got worse (wins over 3: a real drop is known); 3 = provider down.
    if args.save_baseline and not unavailable:
        return _save_baseline(baseline_path, result, blocked_by=hard_failures + errors)
    if args.save_baseline:
        # Scores with cases missing must not become the floor for later runs.
        print("Baseline NOT saved: some cases were not played (provider unavailable)")
    if failures:
        return 1
    return 3 if unavailable else 0


def _save_baseline(path: Path, result: dict, blocked_by: list[str]) -> int:
    """Write the baseline: the floor every later change must reach (Story 7.3, AR-18).

    Refused on a hard-zero failure (it would make an invented Price "normal") or an error case (those
    scores measure an outage, not the Agent). A drop below the OLD baseline does not block it: saving
    is a human choice to accept the new scores, and the table above still shows the drop."""
    if blocked_by:
        print(f"Baseline NOT saved: {len(blocked_by)} blocking failure(s) above (hard zero or error)")
        return 1
    keys = ("model", "temperature", "prompt_version", "dataset", "dataset_version", "scores", "success_measures")
    baseline = {key: result[key] for key in keys}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(baseline, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Baseline saved: {path}")
    return 0


if __name__ == "__main__":
    # Production's log format (one JSON line, WITH extra fields such as the AI error's reason). Python's
    # bare default printed only "agent reply failed", which hid why an "error" case failed in CI.
    # Warnings and up only: the score table above is the report.
    setup_logging()
    logging.getLogger().setLevel(logging.WARNING)
    raise SystemExit(main())
