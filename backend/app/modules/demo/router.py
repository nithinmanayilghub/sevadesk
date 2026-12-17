# The "Demo log-in" route (Story 8.2, FR-29): a visitor tries SevaDesk at once, as the Owner
# of the solo demo Business, with no password.
#
# Safe because: it works only where APP_ENV is local, dev or demo (on staging or production it
# would be a back door), it logs in ONLY as the fixed demo Owner email, and the demo holds only
# fake data. Each try counts against the log-in limit per IP.
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from app.core.client_ip import client_ip
from app.core.db import SessionDep
from app.core.errors import AppError, ErrorEnvelope
from app.core.session_cookie import SessionTokenCookie, set_session_cookie
from app.core.settings import get_settings
from app.core.tenancy import system_scope, tenant_scope
from app.modules.accounts import service as accounts_service
from app.modules.accounts.schemas import MeResponse
from app.modules.business import service as business_service
from app.modules.demo.data import SEED_BUSINESSES

router = APIRouter(prefix="/api/v1")

_ERROR = {"model": ErrorEnvelope}
DEMO_ENVS = frozenset({"local", "dev", "demo"})


class DemoOff(AppError):
    # 404, not 403: on a site with no demo, the route acts as if it does not exist.
    def __init__(self):
        super().__init__(code="demo_off", message="The demo log-in is off on this site.", status_code=404)


@router.post(
    "/demo/login",
    operation_id="demo_log_in",
    responses={401: _ERROR, 404: _ERROR, 422: _ERROR, 429: _ERROR, 503: _ERROR},
)
def demo_log_in(
    request: Request, response: Response, session: SessionDep, old_token: SessionTokenCookie = None
) -> MeResponse:
    if not _demo_on():
        raise DemoOff()
    accounts_service.count_login_try(client_ip(request))
    # A shared phone: end the previous person's session first, like /login (D11).
    accounts_service.end_session(session, old_token)
    token, actor = accounts_service.start_session_for_email(session, SEED_BUSINESSES["solo"].owner_email)
    set_session_cookie(response, token)
    return accounts_service.me_response(session, actor)


class DemoStatus(BaseModel):
    enabled: bool  # True: the login page shows the "Demo log-in" button
    # The solo demo Business's Chat Page slug, or None when the demo is off or not seeded yet.
    # It changes on every reset, so the landing page asks for it here (Story 8.3).
    chat_slug: str | None


@router.get("/demo", operation_id="get_demo_status")
def demo_status(session: SessionDep) -> DemoStatus:
    """Is the demo on here, and where is its Chat Page? One frontend image serves every site
    (demo, AWS), so the login and landing pages ask at run time and show demo controls only
    where they work."""
    if not _demo_on():
        # Production and staging answer from the setting alone: no database lookup at all.
        return DemoStatus(enabled=False, chat_slug=None)
    # "Which Business owns this email?" searches every Business: the audited exception (AR-6).
    # Known limit: one audit line per landing or login view, on demo sites only (fake data).
    with system_scope("demo_status"):
        business_id = accounts_service.business_id_for_email(session, SEED_BUSINESSES["solo"].owner_email)
    if business_id is None:
        return DemoStatus(enabled=True, chat_slug=None)  # not seeded yet
    # The Business row is read only inside its own tenant.
    with tenant_scope(business_id):
        return DemoStatus(enabled=True, chat_slug=business_service.current_chat_slug(session))


def _demo_on() -> bool:
    return get_settings().app_env in DEMO_ENVS
