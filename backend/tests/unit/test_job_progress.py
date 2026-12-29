# Job Progress (Story 9.2, FR-33): the pure rules in bookings/status.py.
# - job_progress: how far the Technician is, worked out from the saved step times.
# - possible_steps: which steps the Technician may still tap.
# - step_saved: did this step happen already? (A repeated tap must change nothing.)
# No database here: each Booking lives only in memory.
from datetime import UTC, datetime, timedelta

import pytest

from app.modules.bookings.models import Booking
from app.modules.bookings.status import job_progress, possible_steps, step_saved

END_OF_TODAY = datetime(2026, 11, 30, 18, 30, tzinfo=UTC)  # = Tue 1 Dec 00:00 in India
TODAY = END_OF_TODAY - timedelta(hours=14)  # = Mon 10:00 in India
T1 = TODAY - timedelta(minutes=20)
T2 = TODAY + timedelta(minutes=5)


def _job(
    state: str = "confirmed",
    starts_at: datetime = TODAY,
    on_the_way_at: datetime | None = None,
    started_at: datetime | None = None,
) -> Booking:
    return Booking(state=state, starts_at=starts_at, on_the_way_at=on_the_way_at, started_at=started_at)


@pytest.mark.parametrize(
    ("on_the_way_at", "started_at", "expected"),
    [
        (None, None, "not_started"),
        (T1, None, "on_the_way"),
        (T1, T2, "started"),
        (None, T2, "started"),  # "On the way" was skipped
    ],
)
def test_progress_comes_from_the_step_times(on_the_way_at, started_at, expected):
    assert job_progress(_job(on_the_way_at=on_the_way_at, started_at=started_at)) == expected


@pytest.mark.parametrize(
    ("on_the_way_at", "started_at", "expected"),
    [
        (None, None, ("on_the_way", "started", "done")),
        (T1, None, ("started", "done")),
        (T1, T2, ("done",)),
        (None, T2, ("done",)),  # no way back to the skipped step
    ],
)
def test_only_later_steps_are_possible(on_the_way_at, started_at, expected):
    assert possible_steps(_job(on_the_way_at=on_the_way_at, started_at=started_at), END_OF_TODAY) == expected


@pytest.mark.parametrize("state", ["requested", "declined", "expired", "completed", "cancelled"])
def test_no_steps_unless_confirmed(state):
    assert possible_steps(_job(state=state), END_OF_TODAY) == ()


@pytest.mark.parametrize(
    ("starts_at", "count"),
    [
        (END_OF_TODAY - timedelta(minutes=1), 3),  # the last minute of today
        (END_OF_TODAY, 0),  # 00:00 tomorrow is tomorrow
        (END_OF_TODAY - timedelta(days=9), 3),  # an old job is still work to do
    ],
)
def test_steps_stop_at_the_end_of_today(starts_at, count):
    assert len(possible_steps(_job(starts_at=starts_at), END_OF_TODAY)) == count


def test_step_saved_reads_the_steps_own_time():
    skipped = _job(started_at=T2)
    assert step_saved(skipped, "started") is True
    assert step_saved(skipped, "on_the_way") is False  # skipped is not saved
    assert step_saved(skipped, "done") is False


def test_old_completed_booking_counts_as_done():
    # Completed before Story 9.2: no completed_at. The state is what says "done".
    row = _job(state="completed")
    assert row.completed_at is None
    assert step_saved(row, "done") is True
