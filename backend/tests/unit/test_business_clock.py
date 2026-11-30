# The Business clock (refactor after Epic 5, AR-5): one reading of "now" plus the Business's
# timezone. Every Business-time rule ("today", local midnight) is worked out here, so no other
# module does timezone math, and tests fix time in ONE place (business_service._now).
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from app.modules.business.schemas import BusinessClock

IST = ZoneInfo("Asia/Kolkata")


def test_today_is_the_business_date_not_the_utc_date():
    # Behaviour: 19:00 UTC on Mon 30 Nov is already 00:30 on Tue 1 Dec in India.
    clock = BusinessClock(timezone="Asia/Kolkata", now=datetime(2026, 11, 30, 19, 0, tzinfo=UTC))
    assert clock.today == date(2026, 12, 1)


def test_midnight_is_local_midnight():
    # Behaviour: a day starts at 00:00 on the Business clock, which is 18:30 UTC the day before.
    clock = BusinessClock(timezone="Asia/Kolkata", now=datetime(2026, 11, 30, 6, 0, tzinfo=UTC))
    assert clock.midnight(date(2026, 12, 1)) == datetime(2026, 12, 1, 0, 0, tzinfo=IST)
    assert clock.midnight(date(2026, 12, 1)) == datetime(2026, 11, 30, 18, 30, tzinfo=UTC)


def test_tz_is_the_business_timezone():
    clock = BusinessClock(timezone="Asia/Kolkata", now=datetime(2026, 11, 30, 6, 0, tzinfo=UTC))
    assert clock.tz == IST
