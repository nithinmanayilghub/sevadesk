# The Calendar window (story 5.4): which days a view shows. A pure function, no database.
from datetime import date

from app.modules.bookings.service import _calendar_window


def test_day_view_is_one_day():
    day = date(2026, 12, 2)
    assert _calendar_window("day", day) == (day, 1)


def test_week_view_starts_on_monday():
    # A Sunday belongs to the week that started six days before.
    assert _calendar_window("week", date(2026, 12, 6)) == (date(2026, 11, 30), 7)


def test_week_view_of_a_monday_starts_that_day():
    assert _calendar_window("week", date(2026, 11, 30)) == (date(2026, 11, 30), 7)
