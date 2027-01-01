# The AI's first job in the Owner Assistant (stories 10.1 and 10.2, FR-35, FR-37): read the question
# and fill in the report request (request.py). One AI call, one tool.
#
#   question -> AI -> make_report(topic=..., period=...) -> ReportRequest checks it -> or a Refusal
#
# The AI gets the question with phone numbers hidden, today's date, and the Service names. It gets
# no Booking, no Customer, no Technician and no number, so it cannot leak or invent one.
# A follow-up ("And last month?") needs the question before it. The AI remembers nothing between two
# calls, so we send that question and its request along.
# Its text is never used: an answer without the tool call counts as "cannot answer".
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal, get_args

from pydantic import ValidationError

from app.modules.agent.ai import AIModel, ToolSpec, Turn
from app.modules.agent.metered import metered_reply
from app.modules.agent.prompts import Prompt
from app.modules.assistant.request import PeriodKind, ReportRequest, Split, Topic
from app.modules.bookings.schemas import BookingState
from app.modules.business.schemas import ServiceOut

# A changed prompt is a new file (AR-17), so each trace names the prompt that made it.
_VERSION = "ask.v2"
ASK_PROMPT = Prompt(
    version=_VERSION,
    template=(Path(__file__).parent / "prompts" / f"{_VERSION}.md").read_text(encoding="utf-8"),
)

_DATE = {"type": "string", "description": "YYYY-MM-DD. Only with the kind dates."}
_PERIOD = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": list(get_args(PeriodKind))},
        "start_date": _DATE,
        "end_date": _DATE,
    },
    "required": ["kind"],
    "additionalProperties": False,
}

# The same fields as ReportRequest, plus follow_up; the lists of allowed words come from the same types.
REPORT_TOOL = ToolSpec(
    name="make_report",
    description="Say what to count to answer the owner's question. Our code counts it.",
    parameters={
        "type": "object",
        "properties": {
            "follow_up": {"type": "boolean", "description": "Does it only change the question before?"},
            # cannot_answer is not a Topic, so ReportRequest refuses it like any unusable form.
            "topic": {"type": "string", "enum": [*get_args(Topic), "cannot_answer"]},
            "status": {"type": "string", "enum": list(get_args(BookingState))},
            "service_id": {"type": "string", "description": "One Service's id from the list."},
            "split_by": {"type": "string", "enum": list(get_args(Split))},
            "period": _PERIOD,
            "compare_to": _PERIOD,
        },
        "required": ["follow_up", "topic"],
        "additionalProperties": False,
    },
)

# Why there is no request: we cannot answer it, or it is a follow-up with no question before it.
Refusal = Literal["cannot_answer", "needs_full_question"]


@dataclass(frozen=True)
class PreviousQuestion:
    """The question a follow-up changes, and the request it became."""

    question: str  # its phone numbers are hidden
    request: ReportRequest


def understand(
    ai: AIModel,
    business_id: uuid.UUID,
    safe_question: str,
    services: Sequence[ServiceOut],
    today: date,
    deadline: float,
    previous: PreviousQuestion | None,
) -> ReportRequest | Refusal:
    """What the question asks for, checked, or why there is no request.

    safe_question: the question AFTER hide_phones (core/masking.py). today: the Business date.
    deadline: a time.monotonic() value. NoAIReply (the AI failed, or a limit is reached) passes
    through: that is "try again later", not "cannot answer"."""
    system = ASK_PROMPT.render(
        today=f"{today:%A}, {today.day} {today:%B %Y}",
        # After today on purpose: a Service name with "{today}" in it is then not filled in.
        services="\n".join(f"- {service.service_id}: {service.name}" for service in services),
        previous=_for_the_ai(previous),  # last, for the same reason
    )
    turns = [Turn("customer", safe_question)]  # "customer" is the port's name for the person who asks
    reply = metered_reply(ai, business_id, ASK_PROMPT.version, system, turns, deadline, tools=[REPORT_TOOL])
    if reply.tool_call is None or reply.tool_call.name != REPORT_TOOL.name:
        return "cannot_answer"
    fields = dict(reply.tool_call.arguments)  # a copy: the AI's reply stays as it was
    follow_up = fields.pop("follow_up", False)
    if not isinstance(follow_up, bool):
        return "cannot_answer"
    if follow_up and previous is None:
        # Whatever else the AI filled in, it is a guess: the Owner named only a part.
        return "needs_full_question"
    try:
        return ReportRequest.model_validate(fields)
    except ValidationError:
        return "cannot_answer"


def _for_the_ai(previous: PreviousQuestion | None) -> str:
    if previous is None:
        return "(none)"
    question = json.dumps(previous.question, ensure_ascii=False)  # in quotes: it is one text, not our rules
    return f"{question}\nIts report request: {previous.request.model_dump_json(exclude_none=True)}"
