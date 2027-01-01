# The Owner Assistant's use case (story 10.1, FR-35 to FR-37): one question in, one exact answer out.
#
#   1. Role check, then the rate limit (a question costs money).
#   2. Hide phone numbers in the question.
#   3. Short transaction 1: read the Service names and the Business clock. Close it.
#   4. The AI fills in the report request (understand.py). No transaction is open here (AR-4).
#   5. Short transaction 2: code calculates every number (report.py).
#   6. Code writes the words (wording.py).
#
# Read only: nothing is saved. The question and the answer are never logged (AD-13).
import logging
import time

from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.errors import AppError
from app.core.masking import hide_phones
from app.core.rate_limit import AttemptLimiter
from app.core.redis_client import get_redis
from app.core.tenancy import tenant_scope
from app.modules.accounts import service as accounts_service
from app.modules.accounts.schemas import Actor, Permission
from app.modules.agent.ai import AIConfigError, AIModel, get_ai
from app.modules.agent.metered import NoAIReply
from app.modules.assistant.report import Report, UnknownService, calculate
from app.modules.assistant.schemas import AnswerOut
from app.modules.assistant.understand import understand
from app.modules.assistant.wording import cannot_answer, language_of, write_answer
from app.modules.business import service as business_service

logger = logging.getLogger(__name__)

# Per member: enough for a person, too few for a script. Each question is one paid AI call.
ASK_LIMIT = 10
ASK_WINDOW_SECONDS = 60
# The Owner waits on the page, so the AI gets less time than in a chat turn (15 s).
ASK_DEADLINE_SECONDS = 12.0
# One message for every "no AI" case: a limit, an outage, a missing key. The rest of the app works.
NO_AI_MESSAGE = "We can't answer questions right now. Please try again later."


class TooManyQuestions(AppError):
    def __init__(self, retry_after: int):
        super().__init__(
            code="too_many_requests",
            message="Too many questions. Please try again in a minute.",
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )


class AssistantUnavailable(AppError):
    def __init__(self):
        super().__init__(code="dependency_unavailable", message=NO_AI_MESSAGE, status_code=503)


def ask(actor: Actor, question: str) -> AnswerOut:
    """The answer to an Owner's question. Opens its own transactions: the caller must not hold one."""
    accounts_service.require_roles(actor, Permission.ASK_ABOUT_BUSINESS)
    _count_question(actor)
    language = language_of(question)
    try:
        report = work_out(actor, hide_phones(question), get_ai())
    except NoAIReply as error:
        _log(error.reason)
        raise AssistantUnavailable from None
    except AIConfigError:
        _log("ai_not_configured")
        raise AssistantUnavailable from None
    if report is None:
        _log("cannot_answer")
        return cannot_answer(language)
    _log("answered", report)
    return write_answer(report, language)


def work_out(actor: Actor, safe_question: str, ai: AIModel) -> Report | None:
    """The exact numbers for a question with its phone numbers hidden. None = we cannot answer it.
    The evals call this too, so they test what the Owner gets. Raises NoAIReply."""
    deadline = time.monotonic() + ASK_DEADLINE_SECONDS
    with tenant_scope(actor.business_id):
        with Session(get_engine()) as session, session.begin():
            services = business_service.list_services(session, actor).services
            # Read once: "today" is the same day for the AI and for the numbers, also at midnight.
            clock = business_service.business_clock(session)
        # The connection is back in the pool: a slow AI cannot use up the database's connections.
        request = understand(ai, actor.business_id, safe_question, services, clock.today, deadline)
        if request is None:
            return None
        with Session(get_engine()) as session, session.begin():
            try:
                return calculate(session, actor, request, clock)
            except UnknownService:  # the AI made up an id, or it is another Business's Service
                return None


def _count_question(actor: Actor) -> None:
    """Count one question of this member. Raises 429 over the limit, or 503 when Redis is down."""
    limiter = AttemptLimiter(get_redis(), "assistant_ask", ASK_LIMIT, ASK_WINDOW_SECONDS, NO_AI_MESSAGE)
    wait = limiter.hit(f"{actor.business_id}:{actor.membership_id}")
    if wait is not None:
        raise TooManyQuestions(retry_after=wait)


def _log(outcome: str, report: Report | None = None) -> None:
    """One line per question: what kind of question, never its words or its numbers."""
    request = report.request if report is not None else None
    logger.info(
        "assistant question finished",
        extra={
            "outcome": outcome,
            "topic": request.topic if request else None,
            "split_by": request.split_by if request else None,
            "compared": request.compare_to is not None if request else None,
        },
    )
