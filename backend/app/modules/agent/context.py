# The turn's facts (story 6.11, AR-13, AD-8): everything the AI needs to know, read by CODE in the
# job's read-only Transaction 1, before any AI call. Before this story the AI asked for facts with
# tools (list_services, get_working_hours), and each ask cost a full AI call.
#
# Every read goes through a front door (inbox.service, business.service), and only for THIS
# Conversation: never the stored name or chats of a Customer matched by phone (AR-10).
# Services carry an id and a name only, never a Price; open days say open or closed, never times.
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.orm import Session

from app.modules.agent.ai import Turn
from app.modules.agent.prompts import REPLY_PROMPT
from app.modules.agent.steps import ServiceFact, current_step
from app.modules.business import service as business_service
from app.modules.inbox import service as inbox_service
from app.modules.inbox.schemas import MessageOut

# The most characters of chat history the AI sees (on top of inbox's 30-Message limit). It keeps
# the prompt, and so the monthly-budget reserve, small. 8000 characters is about 2000 English tokens.
HISTORY_CHAR_LIMIT = 8000
# Fixed English names: strftime("%a") would follow the server's language setting.
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass(frozen=True)
class TurnFacts:
    """What the Agent knows at the start of a turn. turns: the capped chat history.
    missing: the booking details still to collect, names only. open_days: (weekday, open)."""

    business_name: str
    turns: list[Turn]
    missing: list[str]
    services: list[ServiceFact]
    open_days: list[tuple[str, bool]]


def as_turns(history: list[MessageOut]) -> list[Turn]:
    # The Customer on one side; the Agent, a team member, or the system on the other.
    return [Turn("customer" if m.author_type == "customer" else "business", m.body) for m in history]


def cap_history(turns: list[Turn]) -> list[Turn]:
    """The newest turns whose text fits in HISTORY_CHAR_LIMIT, oldest first. The newest turn is
    always kept, even alone over the limit: it is the Message the Agent must answer."""
    kept: list[Turn] = []
    total = 0
    for turn in reversed(turns):
        total += len(turn.text)
        if kept and total > HISTORY_CHAR_LIMIT:
            break
        kept.append(turn)
    return kept[::-1]


def read_facts(session: Session, conversation_id: uuid.UUID, history: list[MessageOut]) -> TurnFacts:
    """The turn's facts. The caller is in Transaction 1, inside the chat's tenant_scope.
    history: inbox.service.agent_history's Messages (already at most 30)."""
    today = business_service.business_clock(session).today
    days = [today + timedelta(days=offset) for offset in range(7)]
    hours = business_service.open_hours(session, days)
    return TurnFacts(
        business_name=business_service.business_name(session),
        turns=cap_history(as_turns(history)),
        missing=inbox_service.missing_booking_details(session, conversation_id),
        services=[ServiceFact(str(s.service_id), s.name) for s in business_service.list_active_services(session)],
        open_days=[(_WEEKDAYS[day.weekday()], hours[day] is not None) for day in days],
    )


def system_prompt(facts: TurnFacts, missing: Sequence[str]) -> str:
    """The system prompt for one AI call. missing is passed apart from facts: after a save in
    this turn, the second call must see the NEW missing list and step (story 6.11)."""
    services = "\n".join(f"- {s.service_id}: {s.name}" for s in facts.services)
    return REPLY_PROMPT.render(
        business_name=facts.business_name,
        step=current_step(missing),
        missing_details=", ".join(missing) or "none",
        services=("\n" + services) if services else "none (do not ask which Service)",
        open_days=", ".join(f"{day}: {'open' if is_open else 'closed'}" for day, is_open in facts.open_days),
    )
