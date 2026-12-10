# The Booking Request expiry sweep (Story 6.9; FR-18a, AR-6, AR-14, AR-22).
#
# A request is open for 12 h (REQUEST_TTL). "Expired" is already worked out ON READ
# (status.py): from that moment every read and count treats it as expired and its Slot as free.
# The sweep only WRITES it down, so the table tells the truth too.
#
# How it runs (worker.py):
#   1. Every hour, a cron calls due_businesses(): ONE cross-tenant read (audited system_scope)
#      that lists the Businesses with an overdue request. Hourly, not every minute, so an idle
#      Postgres (Neon) can sleep (AR-22).
#   2. The cron enqueues one job per Business. Each job gets its business_id from the job
#      payload (AR-6) and calls expire_business(): its own tenant scope, its own transaction.
#      One Business's failure never stops another's.
#
# Not a capacity write: an overdue request is already not live (status.is_live), so expiring it
# frees nothing a count still sees. So it takes no capacity lock. Race safety comes from the
# guarded UPDATE alone (repository.expire_due): a Staff Confirm and the sweep on the same row
# cannot both win. tests/integration/test_expiry_race.py proves it.
import uuid
from datetime import datetime

from opentelemetry import trace
from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.tenancy import system_scope, tenant_scope
from app.core.versions import mark_conversation_changed
from app.modules.bookings.repository import BookingRepository, businesses_with_due_requests
from app.modules.business import service as business_service


def expire_due_requests(session: Session) -> int:
    """Write down this Business's overdue requests as 'expired'. Returns how many changed.

    Run inside a tenant scope. No Role check: a system job, no User (like create_request).
    No commit: the entry point (expire_business) owns the transaction (AR-4).
    """
    now = business_service.business_clock(session).now  # THE one clock of Business time
    chats = BookingRepository(session).expire_due(now)
    # Bump each chat's version (AD-7). Without it, an open Chat Page's "no change" poll would
    # never read Postgres again. The bump happens only at commit (core/versions.py).
    for conversation_id in {chat for chat in chats if chat is not None}:
        mark_conversation_changed(session, conversation_id)
    trace.get_current_span().add_event("booking.expired", {"count": len(chats)})  # a count, no ids (AD-13)
    return len(chats)


def due_businesses(now: datetime) -> list[uuid.UUID]:
    """Entry point for the hourly cron: which Businesses have an overdue request. Read only.

    `now` is a parameter: there is no Business yet, so there is no Business clock to read.
    """
    with Session(get_engine()) as session, system_scope("expiry_sweep"):
        return businesses_with_due_requests(session, now)


def expire_business(business_id: uuid.UUID) -> int:
    """Entry point for one Business's expire_requests job: one tenant scope, one transaction."""
    with tenant_scope(business_id), Session(get_engine()) as session, session.begin():
        return expire_due_requests(session)
