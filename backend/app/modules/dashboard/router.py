# HTTP route of the dashboard module (story 8.1, FR-28), for Owner and Staff (the Role check is
# in service.py):
# - GET /api/v1/dashboard: today at a glance. The screen polls it every 5 s (AD-7), so it counts
#   against the same per-member poll limit as the Inbox, before any of its own queries.
#   No version short-circuit: each poll reads Postgres. An accepted exception to AD-7's cheap
#   polls (see ARCHITECTURE-SPINE, AD-7, Story 8.1): it runs only while a tab is visible.
from fastapi import APIRouter

from app.core.db import SessionDep
from app.core.errors import ErrorEnvelope
from app.modules.accounts.dependencies import ActorDep
from app.modules.dashboard import service
from app.modules.dashboard.schemas import DashboardOut
from app.modules.inbox import service as inbox_service

router = APIRouter(prefix="/api/v1")

# Listed so the OpenAPI schema (and so the frontend types) know the error shape.
_ERROR = {"model": ErrorEnvelope}


@router.get(
    "/dashboard",
    operation_id="get_dashboard",
    responses={401: _ERROR, 403: _ERROR, 429: _ERROR, 503: _ERROR},
)
def get_dashboard(session: SessionDep, actor: ActorDep) -> DashboardOut:
    inbox_service.count_inbox_poll(actor)  # the poll limit first, before the service's queries
    return service.get_dashboard(session, actor)
