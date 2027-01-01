# The demo reset (Story 8.2, FR-29): put the demo Businesses back to their seeded state.
#
# 1. Find the demo Businesses by their seed Owner emails (data.py). A real Business can never
#    have one: an email belongs to one User, and the seed already holds these.
# 2. Delete each one's rows, module by module, inside ITS tenant scope only. The order is the
#    foreign keys' order: rows that point at others go first.
# 3. Seed both again, with their chats and Bookings.
# All in the caller's ONE transaction (AD-15): if any step fails, nothing changes.
import logging
import secrets

from sqlalchemy.orm import Session

from app.core.tenancy import system_scope, tenant_scope
from app.modules.accounts import service as accounts_service
from app.modules.assistant import service as assistant_service
from app.modules.bookings import service as bookings_service
from app.modules.business import service as business_service
from app.modules.demo.chats import seed_activity
from app.modules.demo.data import SEED_BUSINESSES
from app.modules.demo.seed import SeededBusiness, seed_business
from app.modules.inbox import service as inbox_service

logger = logging.getLogger(__name__)


def seed_demo(session: Session) -> dict[str, SeededBusiness]:
    """Make every demo Business with its activity. Fails (EmailTaken) if one already exists."""
    made = {}
    for key, spec in SEED_BUSINESSES.items():
        # A random password, never kept: nobody logs in to the demo by password (Demo log-in).
        seeded = seed_business(session, spec, secrets.token_urlsafe(16))
        seed_activity(session, seeded)
        made[key] = seeded
    return made


def delete_demo(session: Session) -> int:
    """Delete every demo Business that exists. Returns how many were deleted."""
    # Audited global lookup (AR-6): "which Business owns this email?" searches all Businesses.
    with system_scope("seed"):
        found = [accounts_service.business_id_for_email(session, spec.owner_email) for spec in SEED_BUSINESSES.values()]
    business_ids = [business_id for business_id in found if business_id is not None]
    for business_id in business_ids:
        # Each delete runs ONLY for this Business: the tenant filter is added by the repositories.
        with tenant_scope(business_id):
            assistant_service.delete_business_rows(session)
            bookings_service.delete_business_rows(session)
            inbox_service.delete_business_rows(session)
            accounts_service.delete_business_rows(session)
            business_service.delete_business_rows(session)
    return len(business_ids)


def reset_demo(session: Session) -> dict[str, SeededBusiness]:
    """Delete the demo Businesses (if any), then seed them again. No commit here."""
    deleted = delete_demo(session)
    session.flush()  # the old rows are gone before the seed reuses their emails
    made = seed_demo(session)
    logger.info("demo reset", extra={"deleted": deleted})
    return made
