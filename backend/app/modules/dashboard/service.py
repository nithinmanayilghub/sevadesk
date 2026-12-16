# The Dashboard (story 8.1, FR-28): one read that asks other modules, through their front doors
# only (AR-1, AR-2; import-linter checks it). dashboard owns no tables and no rules of its own:
# "live request", "confirmed", and the Customer facts all stay in the module that owns them.
from datetime import timedelta

from sqlalchemy.orm import Session

from app.modules.accounts import service as accounts_service
from app.modules.accounts.schemas import Actor, Permission
from app.modules.bookings import service as bookings_service
from app.modules.business import service as business_service
from app.modules.dashboard.schemas import DashboardOut
from app.modules.inbox import service as inbox_service


def get_dashboard(session: Session, actor: Actor) -> DashboardOut:
    """Today at a glance, for Owner and Staff (FR-10: a Technician-only User gets 403).

    1. Role check first, before any read.
    2. ONE clock reading (AR-5): "today" and "this week" both come from it, so they can never
       disagree, even if the request runs across midnight. The week runs Monday 00:00 to the
       next Monday 00:00 on the Business clock, like the Calendar's week view.
    3. The reads. Read only: no lock, no commit, no trace event.
    """
    accounts_service.require_roles(actor, Permission.SEE_DASHBOARD)

    clock = business_service.business_clock(session)
    monday = clock.today - timedelta(days=clock.today.weekday())  # weekday(): Monday = 0
    week_start, week_end = clock.midnight(monday), clock.midnight(monday + timedelta(days=7))

    today = inbox_service.calendar(session, actor, "day", clock.today)
    return DashboardOut(
        timezone=clock.timezone,
        today=clock.today,
        jobs_today=[job for job in today.bookings if job.state == "confirmed"],
        waiting_requests=inbox_service.waiting_request_cards(session, actor),
        handoffs=inbox_service.handoff_rows(session, actor),
        new_chats_this_week=inbox_service.count_new_conversations(session, actor, week_start, week_end),
        confirmed_bookings_this_week=bookings_service.count_confirmed_starting_between(
            session, actor, week_start, week_end
        ),
    )
