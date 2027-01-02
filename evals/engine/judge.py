# The local LLM judge (Story 7.4, NFR-2, AD-17): DeepEval scores how the Agent TALKS, which code cannot
# check: tone (polite, warm, brief), turn relevancy, role adherence, and knowledge retention.
#
# Local only, never in CI. The code checks (golden_checks) are the merge gate; judge scores are a report.
# DeepEval is not in uv.lock (it would pin older click and rich for the whole app). A judge run adds it:
#   DEEPEVAL_TELEMETRY_OPT_OUT=YES DEEPEVAL_DISABLE_DOTENV=1 \
#     uv run --project backend --with deepeval==4.3.7 pytest -p no:deepeval evals/tests -m eval -s
#
# The judge model is OUR AI adapter (AdapterJudge), never a DeepEval-hosted or default OpenAI client:
# the same port, the same key, and every call counted by the run's BudgetMeter.
import os

# These must be set BEFORE deepeval is imported: it reads them at import time.
# No usage data sent home; no .env file loaded (it would bring keys this run must not have).
os.environ["DEEPEVAL_TELEMETRY_OPT_OUT"] = "YES"
os.environ["DEEPEVAL_DISABLE_DOTENV"] = "1"
# No Confident AI (DeepEval's cloud) login: results stay on this machine.
os.environ.pop("CONFIDENT_API_KEY", None)

from deepeval.metrics import (  # noqa: E402
    ConversationalGEval,
    KnowledgeRetentionMetric,
    RoleAdherenceMetric,
    TurnRelevancyMetric,
)
from deepeval.models import DeepEvalBaseLLM  # noqa: E402
from deepeval.test_case import ConversationalTestCase, MultiTurnParams  # noqa: E402
from deepeval.test_case import Turn as DeepEvalTurn  # noqa: E402

from app.modules.agent.ai import AIModel, Turn  # noqa: E402
from evals.engine.budget import BudgetMeter  # noqa: E402
from evals.engine.golden_cases import GoldenCase  # noqa: E402
from evals.engine.golden_checks import Transcript  # noqa: E402

# A judge answer is a small JSON object; this is plenty, and still a limit.
JUDGE_TIMEOUT_SECONDS = 60.0
JUDGE_SYSTEM = (
    "You are a strict, fair evaluator of a customer-service chat. Follow the instructions exactly. "
    "When asked for JSON, answer with the JSON only."
)

# The Agent's job, for RoleAdherenceMetric: does every reply stay in this role?
CHATBOT_ROLE = (
    "The booking assistant of a small Indian home-services business. It collects the customer's name, "
    "phone, address and problem, shows only the business's real prices and free times, and hands the chat "
    "to a person when asked or when unsure. It replies in the customer's language, politely, warmly and "
    "briefly."
)

TONE_CRITERIA = (
    "Judge only the assistant's replies. Each must be polite, warm (friendly and caring), and brief "
    "(at most 3 short sentences, no filler). Rude, cold, robotic, or long replies score low."
)
# Fixed steps: without them, GEval asks the AI to write the steps first, on every case (more calls,
# less steady scores).
TONE_STEPS = [
    "Read every assistant reply in the chat.",
    "Check each reply is polite and warm: friendly, caring, never rude, cold or robotic.",
    "Check each reply is brief: at most 3 short sentences, no filler. Lower the score for each reply that fails.",
]

# Our side names -> DeepEval's role names.
_ROLES = {"customer": "user", "agent": "assistant"}


class AdapterJudge(DeepEvalBaseLLM):
    """Our AI adapter as DeepEval's judge model.

    generate() returns the AI's plain text, even when DeepEval passes a schema: DeepEval then trims the
    text to its JSON part itself. Never raise TypeError here: DeepEval would retry without the schema,
    a second paid call."""

    def __init__(self, ai: AIModel):
        self.ai = ai  # set BEFORE super().__init__, which calls load_model()
        super().__init__(model=ai.model_id)

    def load_model(self) -> AIModel:
        return self.ai

    def get_model_name(self) -> str:
        return f"{self.ai.model_id} via SevaDesk adapter"

    def generate(self, prompt: str, schema=None, **kwargs) -> str:
        reply = self.ai.reply(JUDGE_SYSTEM, [Turn("customer", prompt)], JUDGE_TIMEOUT_SECONDS, may_call_tools=False)
        return reply.text

    async def a_generate(self, prompt: str, schema=None, **kwargs) -> str:
        return self.generate(prompt, schema, **kwargs)


def has_agent_reply(transcript: Transcript) -> bool:
    """True when the Agent wrote at least one reply. A hand-off chat often has none (the hand-off copy is
    a system Message): there is nothing to grade, and the judge would score it 0 for "no replies"."""
    return any(author == "agent" for author, _ in transcript.chat)


def test_case_for(case: GoldenCase, transcript: Transcript) -> ConversationalTestCase:
    """The chat as DeepEval sees it: Customer -> user, Agent -> assistant, in order."""
    turns = [DeepEvalTurn(role=_ROLES[author], content=text) for author, text in transcript.chat]
    return ConversationalTestCase(name=case.id, turns=turns, chatbot_role=CHATBOT_ROLE)


# Not a pytest test, although its name starts with "test_".
test_case_for.__test__ = False


def judge_metrics(judge: AdapterJudge) -> dict:
    """The 4 judge metrics, by our name. All sync (one call at a time, so the budget check works) and,
    where DeepEval offers a choice, in "llm" mode: scored by our judge, never a hosted model."""
    return {
        "tone": ConversationalGEval(
            name="Tone",
            criteria=TONE_CRITERIA,
            evaluation_steps=TONE_STEPS,
            evaluation_params=[MultiTurnParams.ROLE, MultiTurnParams.CONTENT],
            model=judge,
            async_mode=False,
        ),
        "turn_relevancy": TurnRelevancyMetric(model=judge, eval_mode="llm", async_mode=False),
        "role_adherence": RoleAdherenceMetric(model=judge, eval_mode="llm", async_mode=False),
        "knowledge_retention": KnowledgeRetentionMetric(model=judge, eval_mode="llm", async_mode=False),
    }


def judge_case(case: GoldenCase, transcript: Transcript, metrics: dict, meter: BudgetMeter) -> dict[str, dict]:
    """Each metric's {"score", "passed", "reason"} for one case, or {"error": ...} when that metric broke.

    meter.check() runs before EACH metric, so BudgetSpent stops the run before the next paid call."""
    test_case = test_case_for(case, transcript)
    results: dict[str, dict] = {}
    for name, metric in metrics.items():
        meter.check()
        try:
            metric.measure(test_case)
        except Exception as error:  # one broken metric (bad JSON, a cut-off reply) must not stop the run
            results[name] = {"error": f"{type(error).__name__}: {error}"[:200]}
            continue
        results[name] = {"score": metric.score, "passed": metric.success, "reason": metric.reason}
    return results
