# HTTP route of the assistant module (story 10.1, FR-35), for the Owner only (the Role check is in
# service.py):
# - POST /api/v1/assistant/questions: one question in, one answer in words out. It is a POST, so the
#   question is in the body and never in a URL (URLs end up in logs).
from fastapi import APIRouter

from app.core.db import SessionDep
from app.core.errors import ErrorEnvelope
from app.modules.accounts.dependencies import ActorDep
from app.modules.assistant import service
from app.modules.assistant.schemas import AnswerOut, AskIn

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
