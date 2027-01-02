# The local judge run (Story 7.4, NFR-2): `pytest -m eval`. NEVER in CI (no -m eval there, no deepeval).
#
# For every reviewed Golden case: play it on the real Agent, run the 6 code checks, and, only when all 6
# pass, let the DeepEval judge score tone, turn relevancy, role adherence and knowledge retention.
# (A case that fails a code check is already broken; grading its tone would waste money.)
# Every AI call (Agent and judge) is counted; the run stops at EVAL_BUDGET_USD (default $0.50).
#
# Run from the repo root, in WSL, with Docker running and the AI env vars exported:
#   DEEPEVAL_TELEMETRY_OPT_OUT=YES DEEPEVAL_DISABLE_DOTENV=1 \
#     uv run --project backend --with deepeval==4.3.7 pytest -p no:deepeval evals/tests -m eval -s
import json
from statistics import mean

import pytest

pytest.importorskip("deepeval")  # CI has no deepeval: skip at import, before the module below loads

from app.modules.agent.ai import get_ai  # noqa: E402
from app.modules.agent.prompts import REPLY_PROMPT  # noqa: E402
from evals.engine import judge  # noqa: E402
from evals.engine.budget import BudgetMeter, BudgetSpent, MeteredAI, budget_from_env  # noqa: E402
from evals.engine.golden_cases import dataset_version, reviewed_cases  # noqa: E402
from evals.engine.golden_checks import GOLDEN_CHECKS  # noqa: E402
from evals.engine.play import play_case  # noqa: E402
from evals.run_agent_eval import EVALS_DIR, _ai_env_problem  # noqa: E402

METRICS = ("tone", "turn_relevancy", "role_adherence", "knowledge_retention")


@pytest.mark.eval
def test_judge_scores_the_cases_that_pass_the_code_checks(world):
    problem = _ai_env_problem()
    if problem:
        pytest.fail(problem)
    meter = BudgetMeter(budget_from_env())  # a bad EVAL_BUDGET_USD fails here, before any paid call
    ai = MeteredAI(get_ai(), meter)  # the Agent AND the judge: one budget for the whole run
    metrics = judge.judge_metrics(judge.AdapterJudge(ai))
    cases = reviewed_cases()

    judged: dict[str, dict] = {}
    skipped: list[str] = []  # failed a code check
    no_reply: list[str] = []  # passed, but the Agent wrote no reply (a hand-off): nothing to grade
    stopped = False
    try:
        for index, case in enumerate(cases):
            meter.check()
            transcript = play_case(world, case, ai, index)
            if not all(check(case, transcript) for check in GOLDEN_CHECKS.values()):
                skipped.append(case.id)
                continue
            if not judge.has_agent_reply(transcript):
                no_reply.append(case.id)
                continue
            judged[case.id] = judge.judge_case(case, transcript, metrics, meter)
    except BudgetSpent as error:
        stopped = True
        print(f"\nSTOPPED at budget: {error}")

    # The report: one line per judged case, then the average of each metric.
    print(
        f"\nJudge run: {len(judged)} judged, {len(skipped)} skipped by the code checks, "
        f"{len(no_reply)} with no Agent reply, ${meter.spent_usd:.4f}"
    )
    for case_id, results in judged.items():
        cells = [_cell(results.get(name)) for name in METRICS]
        print(f"  {case_id:<45}" + "  ".join(f"{name} {cell}" for name, cell in zip(METRICS, cells, strict=True)))
    averages = {name: _average(judged, name) for name in METRICS}
    print("  average  " + "  ".join(f"{name} {'n/a' if v is None else f'{v:.2f}'}" for name, v in averages.items()))

    errors = [
        f"{case_id}: {name}: {r['error']}" for case_id, rs in judged.items() for name, r in rs.items() if "error" in r
    ]
    out = EVALS_DIR / "results" / "judge.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "model": ai.model_id,
                "prompt_version": REPLY_PROMPT.version,
                "dataset_version": dataset_version(cases),
                "budget_usd": meter.limit_usd,
                "spent_usd": meter.spent_usd,
                "stopped_at_budget": stopped,
                "averages": averages,
                "skipped_by_code_checks": skipped,
                "no_agent_reply": no_reply,
                "cases": judged,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    # Judge scores are a report, never a gate. The run only fails when its result cannot be trusted.
    assert not stopped, "the budget stopped the run: the scores are partial"
    assert not errors, "judge errors:\n" + "\n".join(errors)


def _cell(result: dict | None) -> str:
    if result is None:
        return "-"
    return "ERR" if "error" in result else f"{result['score']:.2f}"


def _average(judged: dict[str, dict], name: str) -> float | None:
    scores = [r[name]["score"] for r in judged.values() if "score" in r.get(name, {})]
    return mean(scores) if scores else None
