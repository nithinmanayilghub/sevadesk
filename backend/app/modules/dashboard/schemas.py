# The Dashboard's one answer (story 8.1, FR-28). Every part comes from another module's front
# door: dashboard owns no tables (AR-1). No revenue: there are no invoices before P2 (FR-28).
from datetime import date

from pydantic import BaseModel

from app.modules.bookings.schemas import CalendarBooking
from app.modules.inbox.schemas import BookingRequestCard, InboxRow


class DashboardOut(BaseModel):
    """Today at a glance, for Owner and Staff. Personal data (names, phones): never logged (AD-13)."""

    timezone: str  # the Business timezone: show every time in it (UX-DR4)
    today: date  # the Business's date, not the server's
    jobs_today: list[CalendarBooking]  # today's confirmed jobs, earliest first
    waiting_requests: list[BookingRequestCard]  # live Booking Requests, soonest expiry first (FR-18a)
    handoffs: list[InboxRow]  # Conversations in Handoff (Needs Human), newest activity first
    new_chats_this_week: int  # Conversations started this week (Monday to Sunday, Business clock)
    confirmed_bookings_this_week: int  # confirmed or completed jobs that start this week
