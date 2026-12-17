# The demo module's front door for the routes (Story 8.3).
#
# The tenancy steps live here, not in the router, as in every other module: a router only
# turns HTTP into a call and the answer back into HTTP.
from sqlalchemy.orm import Session

from app.core.tenancy import system_scope, tenant_scope
from app.modules.accounts import service as accounts_service
from app.modules.business import service as business_service
from app.modules.demo.data import SEED_BUSINESSES


def solo_chat_slug(session: Session) -> str | None:
    """The solo demo Business's Chat Page slug, or None when the demo is not seeded yet.

    The slug changes on every reset, so the landing page asks for it at run time."""
    # "Which Business owns this email?" searches every Business: the audited exception (AR-6).
    # Known limit: one audit line per landing or login view, on demo sites only (fake data).
    with system_scope("demo_status"):
        business_id = accounts_service.business_id_for_email(session, SEED_BUSINESSES["solo"].owner_email)
    if business_id is None:
        return None
    # The Business row is read only inside its own tenant: a bug here cannot reach another one.
    with tenant_scope(business_id):
        return business_service.current_chat_slug(session)
