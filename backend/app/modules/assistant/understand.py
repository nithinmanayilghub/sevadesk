# The AI's one job in the Owner Assistant (story 10.1, FR-35, FR-37): read the question and fill in
# the report request (request.py). One AI call, one tool.
#
#   question -> AI -> make_report(topic=..., period=...) -> ReportRequest checks it -> or None
#
# The AI gets the question with phone numbers hidden, today's date, and the Service names. It gets
# no Booking, no Customer, no Technician and no number, so it cannot leak or invent one.
# Its text is never used: an answer without the tool call counts as "cannot answer".
import uuid
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import get_args

from pydantic import ValidationError

from app.modules.agent.ai import AIModel, ToolSpec, Turn
from app.modules.agent.metered import metered_reply
from app.modules.agent.prompts import Prompt
from app.modules.assistant.request import PeriodKind, ReportRequest, Split, Topic
from app.modules.bookings.schemas import BookingState
from app.modules.business.schemas import ServiceOut

# A changed prompt is a new file (AR-17), so each trace names the prompt that made it.
_VERSION = "ask.v1"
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

# The same fields as ReportRequest; the lists of allowed words come from the same types.
REPORT_TOOL = ToolSpec(
    name="make_report",
    description="Say what to count to answer the owner's question. Our code counts it.",
    parameters={
        "type": "object",
        "properties": {
            # cannot_answer is not a Topic, so ReportRequest refuses it like any unusable form.
            "topic": {"type": "string", "enum": [*get_args(Topic), "cannot_answer"]},
            "status": {"type": "string", "enum": list(get_args(BookingState))},
            "service_id": {"type": "string", "description": "One Service's id from the list."},
            "split_by": {"type": "string", "enum": list(get_args(Split))},
            "period": _PERIOD,
            "compare_to": _PERIOD,
        },
        "required": ["topic"],
        "additionalProperties": False,
    },
)


def understand(
    ai: AIModel,
    business_id: uuid.UUID,
    safe_question: str,
    services: Sequence[ServiceOut],
    today: date,
    deadline: float,
) -> ReportRequest | None:
    """What the question asks for, checked. None = we cannot answer it.

    safe_question: the question AFTER hide_phones (core/masking.py). today: the Business date.
    deadline: a time.monotonic() value. NoAIReply (the AI failed, or a limit is reached) passes
    through: that is "try again later", not "cannot answer"."""
    system = ASK_PROMPT.render(
        today=f"{today:%A}, {today.day} {today:%B %Y}",
        # Last on purpose: a Service name with "{today}" in it is then not filled in.
        services="\n".join(f"- {service.service_id}: {service.name}" for service in services),
    )
    turns = [Turn("customer", safe_question)]  # "customer" is the port's name for the person who asks
    reply = metered_reply(ai, business_id, ASK_PROMPT.version, system, turns, deadline, tools=[REPORT_TOOL])
    if reply.tool_call is None or reply.tool_call.name != REPORT_TOOL.name:
        return None
    try:
        return ReportRequest.model_validate(reply.tool_call.arguments)
    except ValidationError:
        return None
