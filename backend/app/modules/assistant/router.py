# HTTP routes of the assistant module (stories 10.1 and 10.2, FR-35), for the Owner only (the Role check is in
# service.py):
# - POST /api/v1/assistant/questions: one question in, one answer in words out. It is a POST, so the
#   question is in the body and never in a URL (URLs end up in logs).
# - GET /api/v1/assistant/saved-answers: the list of Saved Answers, the newest first.
# - GET /api/v1/assistant/saved-answers/{saved_answer_id}: one of them, with its old numbers.
# - POST /api/v1/assistant/saved-answers/{saved_answer_id}/ask-again: count it again, now.
import uuid

from fastapi import APIRouter

from app.core.db import SessionDep
from app.core.errors import ErrorEnvelope
from app.modules.accounts.dependencies import ActorDep
from app.modules.assistant import service
from app.modules.assistant.schemas import AnswerOut, AskIn, SavedAnswerOut, SavedAnswersOut

router = APIRouter(prefix="/api/v1")

# Listed so the OpenAPI schema (and so the frontend types) know the error shape.
_ERROR = {"model": ErrorEnvelope}


@router.post(
    "/assistant/questions",
    operation_id="ask_question",
    responses={401: _ERROR, 403: _ERROR, 422: _ERROR, 429: _ERROR, 503: _ERROR},
)
def ask_question(body: AskIn, session: SessionDep, actor: ActorDep) -> AnswerOut:
    # End the log-in check's transaction now: its connection goes back to the pool before the slow
    # AI call (AR-4). Do not use this session after this line; the service opens its own.
    session.commit()
    return service.ask(actor, body.question)


@router.get(
    "/assistant/saved-answers",
    operation_id="list_saved_answers",
    responses={401: _ERROR, 403: _ERROR},
)
def list_saved_answers(session: SessionDep, actor: ActorDep) -> SavedAnswersOut:
    return service.list_saved(session, actor)


@router.get(
    "/assistant/saved-answers/{saved_answer_id}",
    operation_id="get_saved_answer",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 422: _ERROR},
)
def get_saved_answer(saved_answer_id: uuid.UUID, session: SessionDep, actor: ActorDep) -> SavedAnswerOut:
    return service.open_saved(session, actor, saved_answer_id)


@router.post(
    "/assistant/saved-answers/{saved_answer_id}/ask-again",
    operation_id="ask_saved_answer_again",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 422: _ERROR, 429: _ERROR, 503: _ERROR},
)
def ask_saved_answer_again(saved_answer_id: uuid.UUID, session: SessionDep, actor: ActorDep) -> SavedAnswerOut:
    session.commit()  # as in ask_question: no connection waits for the AI
    return service.ask_again(actor, saved_answer_id)
