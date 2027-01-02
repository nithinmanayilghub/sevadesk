# The Owner Assistant's use case (stories 10.1 and 10.2, FR-35 to FR-37): one question in, one exact
# answer out.
#
#   1. Role check, then the rate limit (a question costs money).
#   2. Hide phone numbers in the question.
#   3. Short transaction 1: read the Service names, the Business clock, and this Owner's newest
#      question of today (a follow-up such as "And last month?" needs it). Close it.
#   4. The AI fills in the report request (understand.py). No transaction is open here (AR-4).
#   5. Short transaction 2: code calculates every number (report.py).
#   6. Code writes the plain answer (wording.py).
#   7. The AI says the same in nice sentences, and code checks every number (in_words.py). If this
#      fails in any way, the Owner still gets the plain answer.
#   8. Short transaction 3: save the answer, and keep only the newest 100.
#
# "Ask again" on a Saved Answer starts at step 5: its report request is saved, so no AI decides what
# to count. "this_week" then means the week of today, not the week it was first asked.
#
# The question and the answer are never logged (AD-13).
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime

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
from app.modules.assistant.in_words import WordsOutcome, in_words
from app.modules.assistant.models import SavedAnswer
from app.modules.assistant.report import Report, UnknownService, calculate
from app.modules.assistant.repository import SavedAnswerRepository
from app.modules.assistant.request import ReportRequest
from app.modules.assistant.schemas import AnswerOut, SavedAnswerOut, SavedAnswersOut, SavedLineOut
from app.modules.assistant.understand import PreviousQuestion, Refusal, understand
from app.modules.assistant.wording import about, language_of, refuse, write_answer
from app.modules.business import service as business_service
from app.modules.business.schemas import BusinessClock

logger = logging.getLogger(__name__)

# Per member: enough for a person, too few for a script. Each question is up to two paid AI calls.
ASK_LIMIT = 10
ASK_WINDOW_SECONDS = 60
# The Owner waits on the page, so the AI gets less time than in a chat turn (15 s).
ASK_DEADLINE_SECONDS = 12.0
# The second call has its own limit. The numbers are ready, so the Owner does not wait long for words.
WORDS_DEADLINE_SECONDS = 6.0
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


@dataclass(frozen=True)
class Worked:
    """One answered question. The Owner gets `answer`; the log line and the evals read the rest."""

    answer: AnswerOut
    report: Report
    words_outcome: WordsOutcome
    saved_id: uuid.UUID


def ask(actor: Actor, question: str) -> AnswerOut:
    """The answer to an Owner's question. Opens its own transactions: the caller must not hold one."""
    accounts_service.require_roles(actor, Permission.ASK_ABOUT_BUSINESS)
    _count_question(actor)
    try:
        worked = work_out(actor, hide_phones(question), get_ai())
    except NoAIReply as error:
        _log(error.reason)
        raise AssistantUnavailable from None
    except AIConfigError:
        _log("ai_not_configured")
        raise AssistantUnavailable from None
    if not isinstance(worked, Worked):
        _log(worked)
        return refuse(worked, language_of(question))
    _log("answered", worked)
    return worked.answer


def list_saved(session: Session, actor: Actor) -> SavedAnswersOut:
    """This Business's Saved Answers, the newest first. Every Owner of the Business sees them all."""
    accounts_service.require_roles(actor, Permission.ASK_ABOUT_BUSINESS)
    lines = []
    for row in SavedAnswerRepository(session).newest():
        answer = _answer_in(row)
        lines.append(
            SavedLineOut(
                saved_answer_id=row.id,
                asked_at=row.asked_at,
                language=answer.language,
                about=about(answer),
                result=answer.text,
            )
        )
    return SavedAnswersOut(answers=lines, timezone=business_service.business_clock(session).timezone)


def open_saved(session: Session, actor: Actor, saved_answer_id: uuid.UUID) -> SavedAnswerOut:
    """One Saved Answer as it was. It counts nothing, so the old numbers stay. 404 when it is gone."""
    accounts_service.require_roles(actor, Permission.ASK_ABOUT_BUSINESS)
    row = SavedAnswerRepository(session).get_or_raise(saved_answer_id)
    return SavedAnswerOut(
        saved_answer_id=row.id,
        asked_at=row.asked_at,
        question=row.question,
        answer=_answer_in(row),
        timezone=business_service.business_clock(session).timezone,
    )


def ask_again(actor: Actor, saved_answer_id: uuid.UUID) -> SavedAnswerOut:
    """Count a Saved Answer's request again, now, and save it as a new answer of this member.

    Opens its own transactions: the caller must not hold one. 404 when the answer is gone."""
    accounts_service.require_roles(actor, Permission.ASK_ABOUT_BUSINESS)
    _count_question(actor)  # the words cost money
    with tenant_scope(actor.business_id):
        with Session(get_engine()) as session, session.begin():
            row = SavedAnswerRepository(session).get_or_raise(saved_answer_id)
            question = row.question
            clock = business_service.business_clock(session)
            report = calculate(session, actor, ReportRequest.model_validate(row.request), clock)
        try:
            ai = get_ai()
        except AIConfigError:
            ai = None  # the numbers need no AI
        worked = _word_and_save(actor, question, report, clock, ai)
    _log("asked_again", worked)
    return SavedAnswerOut(
        saved_answer_id=worked.saved_id,
        asked_at=clock.now,
        question=question,
        answer=worked.answer,
        timezone=clock.timezone,
    )


def work_out(actor: Actor, safe_question: str, ai: AIModel) -> Worked | Refusal:
    """The saved answer to a question with its phone numbers hidden, or why there is none.
    The evals call this too, so they test what the Owner gets.

    Raises NoAIReply when the AI cannot read the question. When it cannot write the words, the
    answer has none."""
    deadline = time.monotonic() + ASK_DEADLINE_SECONDS
    with tenant_scope(actor.business_id):
        with Session(get_engine()) as session, session.begin():
            services = business_service.list_services(session, actor).services
            # Read once: "today" is the same day for the AI and for the numbers, also at midnight.
            clock = business_service.business_clock(session)
            previous = _question_before(session, actor, clock)
        # The connection is back in the pool: a slow AI cannot use up the database's connections.
        request = understand(ai, actor.business_id, safe_question, services, clock.today, deadline, previous)
        if not isinstance(request, ReportRequest):
            return request
        with Session(get_engine()) as session, session.begin():
            try:
                report = calculate(session, actor, request, clock)
            except UnknownService:  # the AI made up an id, or it is another Business's Service
                return "cannot_answer"
        return _word_and_save(actor, safe_question, report, clock, ai)


def _word_and_save(
    actor: Actor, safe_question: str, report: Report, clock: BusinessClock, ai: AIModel | None
) -> Worked:
    """Steps 6 to 8: the numbers are ready. ai None = there is no AI, so the answer has no words."""
    language = language_of(safe_question)
    words: str | None = None
    outcome: WordsOutcome = "no_ai"
    if ai is not None:
        words_deadline = time.monotonic() + WORDS_DEADLINE_SECONDS
        words, outcome = in_words(ai, actor.business_id, safe_question, report, language, words_deadline)
    answer = write_answer(report, language).model_copy(update={"words": words})
    with Session(get_engine()) as session, session.begin():
        saved_id = _save(session, actor, clock.now, safe_question, report, answer)
    return Worked(answer, report, outcome, saved_id)


def _question_before(session: Session, actor: Actor, clock: BusinessClock) -> PreviousQuestion | None:
    """This member's newest answered question of today. Yesterday's is too old to be "the one before"."""
    row = SavedAnswerRepository(session).newest_of(actor.membership_id, clock.midnight(clock.today))
    if row is None:
        return None
    return PreviousQuestion(row.question, ReportRequest.model_validate(row.request))


def _save(
    session: Session, actor: Actor, asked_at: datetime, safe_question: str, report: Report, answer: AnswerOut
) -> uuid.UUID:
    """Keep this answer, and only the newest 100. Returns its id."""
    answers = SavedAnswerRepository(session)
    row = answers.add(
        SavedAnswer(
            membership_id=actor.membership_id,
            asked_at=asked_at,
            question=safe_question,
            request=report.request.model_dump(mode="json", exclude_none=True),
            result=answer.model_dump(mode="json", exclude={"words"}),
            words=answer.words,
        )
    )
    answers.trim()
    return row.id


def _answer_in(row: SavedAnswer) -> AnswerOut:
    """The answer as the Owner saw it: the opposite of what _save stores."""
    return AnswerOut.model_validate(row.result | {"words": row.words})


def delete_business_rows(session: Session) -> None:
    """Delete ALL of the current Business's saved answers (the demo reset). No commit here.

    Call it FIRST of the modules: saved answers point at memberships."""
    SavedAnswerRepository(session).delete_where()


def _count_question(actor: Actor) -> None:
    """Count one question of this member. Raises 429 over the limit, or 503 when Redis is down."""
    limiter = AttemptLimiter(get_redis(), "assistant_ask", ASK_LIMIT, ASK_WINDOW_SECONDS, NO_AI_MESSAGE)
    wait = limiter.hit(f"{actor.business_id}:{actor.membership_id}")
    if wait is not None:
        raise TooManyQuestions(retry_after=wait)


def _log(outcome: str, worked: Worked | None = None) -> None:
    """One line per question: what kind of question, never its words or its numbers.
    words: how the second AI call went (ok, refused, no_ai), not the text."""
    request = worked.report.request if worked is not None else None
    logger.info(
        "assistant question finished",
        extra={
            "outcome": outcome,
            "topic": request.topic if request else None,
            "split_by": request.split_by if request else None,
            "words": worked.words_outcome if worked is not None else None,
            "compared": request.compare_to is not None if request else None,
        },
    )
