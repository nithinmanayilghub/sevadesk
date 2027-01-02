# The booking flow (stories 6.11, refactor 2026-12-07): code, not the AI, works out where a booking
# chat stands, which tools the AI may ask for, which chips go under the reply, and the step words
# for the prompt. Tested only through BookingFlow's interface. Pure: no database.
import uuid
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.modules.agent.flow import (
    ALLOWED_TOOLS,
    SLOT_CHIPS,
    BookingFlow,
    ServiceFact,
    SlotTime,
    slot_label,
)
from app.modules.bookings.schemas import QuoteOut
from app.modules.inbox.schemas import ActionChip, PriceChip, ServiceChip, SlotChip

SERVICE_ID = uuid.UUID(int=1)
FAN = ServiceFact(SERVICE_ID, "Fan repair")
FAN_CHIP = ServiceChip(type="service", service_id=SERVICE_ID, label="Fan repair")
ALL_MISSING = ("name", "phone", "address", "problem", "service_id")
QUOTE_ID = uuid.uuid4()


def quote(accepted=False, price_paise=149900) -> QuoteOut:
    expires = datetime(2026, 12, 8, tzinfo=UTC)
    return QuoteOut(
        quote_id=QUOTE_ID, service_id=uuid.uuid4(), price_paise=price_paise, expires_at=expires, accepted=accepted
    )


def flow(missing=("phone",), services=(FAN,), quote=None) -> BookingFlow:
    return BookingFlow(missing=tuple(missing), services=tuple(services), quote=quote)


def test_missing_details_mean_collect():
    # Behaviour: while any detail is missing, the Agent is still collecting.
    assert flow(missing=("phone",)).step == "collect"


def test_no_missing_details_mean_price():
    # Behaviour: all five details saved -> the next step is the Price.
    assert flow(missing=()).step == "price"


def test_collect_allows_save_and_hand_off_only():
    assert flow(missing=("phone",)).allowed_tools == {"save_booking_details", "hand_off"}


def test_price_allows_hand_off_only():
    # Behaviour: after collecting, the AI can only hand off; code does the rest.
    assert flow(missing=()).allowed_tools == {"hand_off"}


@pytest.mark.parametrize("step", ["slot", "sent"])
def test_later_steps_allow_hand_off_only(step):
    # slot and sent come from Story 6.6 facts; their tool rule is already fixed (AR-13).
    assert ALLOWED_TOOLS[step] == {"hand_off"}


def test_service_chips_while_service_missing():
    assert flow(missing=("service_id",)).chips() == [FAN_CHIP]


def test_no_chips_once_service_saved():
    assert flow(missing=("phone",)).chips() == []


def test_no_chips_without_services():
    assert flow(missing=("service_id",), services=()).chips() == []


def test_no_chips_after_collect():
    assert flow(missing=()).chips() == []


def test_save_with_no_result_keeps_the_flow():
    # Behaviour: a tool that saved nothing (an error) leaves the step and the missing list as they were.
    before = flow(missing=ALL_MISSING)
    assert before.after_save(None) == before


def test_save_moves_the_flow_on():
    # Behaviour: the save's REAL missing list gives the new step, chips, and tools (story 6.11).
    after = flow(missing=("service_id",)).after_save([])
    assert after.step == "price"
    assert after.chips() == []
    assert after.allowed_tools == {"hand_off"}


def test_save_keeps_the_services():
    after = flow(missing=("name", "service_id")).after_save(["service_id"])
    assert after.chips() == [FAN_CHIP]


def test_prompt_blanks_list_step_missing_and_services_without_price():
    assert flow(missing=("phone", "address")).prompt_blanks() == {
        "step": "collect",
        "free_times": "none",
        "missing_details": "phone, address",
        "services": f"\n- {SERVICE_ID}: Fan repair",
        "new_booking": "not needed",
        "booking": "none",
    }


def test_prompt_blanks_when_nothing_missing_and_no_services():
    assert flow(missing=(), services=()).prompt_blanks() == {
        "step": "price",
        "missing_details": "none",
        "services": "none (do not ask which Service)",
        "new_booking": "not needed",
        "free_times": "none",
        "booking": "none",
    }


@pytest.mark.parametrize(
    ("state", "progress", "words"),
    [
        ("requested", "not_started", "waiting for the team to confirm"),
        ("confirmed", "not_started", "confirmed by the team"),
        ("confirmed", "on_the_way", "confirmed, and the technician is on the way"),
        ("confirmed", "started", "confirmed, and the technician started the job"),
        ("completed", "started", "finished"),
        ("cancelled", "on_the_way", "none"),
    ],
)
def test_prompt_says_where_the_booking_stands(state, progress, words):
    # Behaviour (Story 9.3 review): CODE says how far THIS job is. A line in the chat may be about
    # another job, or may be missing.
    known = BookingFlow(missing=(), services=(FAN,), booking_state=state, progress=progress)
    assert known.prompt_blanks()["booking"] == words


def test_a_new_request_forgets_the_old_progress():
    moving = BookingFlow(missing=(), services=(FAN,), booking_state="confirmed", progress="on_the_way")
    assert moving.with_booking("requested").prompt_blanks()["booking"] == "waiting for the team to confirm"
    assert moving.new_round([]).prompt_blanks()["booking"] == "none"


# ---------------------------------------------------------------- the Price quote (Story 6.5)
def test_no_quote_means_price():
    # Behaviour: all details saved but no quote yet -> still the price step (code makes the quote).
    assert flow(missing=(), quote=None).step == "price"


def test_unaccepted_quote_means_price():
    # Behaviour: the Price was shown but not accepted -> the chat waits at price.
    assert flow(missing=(), quote=quote(accepted=False)).step == "price"


def test_accepted_quote_means_slot():
    # Behaviour: a tapped Accept moves the chat on to picking a time.
    assert flow(missing=(), quote=quote(accepted=True)).step == "slot"


def test_missing_details_beat_an_accepted_quote():
    # Behaviour: a Service turned off after the accept is missing again -> back to collect.
    assert flow(missing=("service_id",), quote=quote(accepted=True)).step == "collect"


def test_price_chips_carry_quote_and_no():
    # Behaviour: at price, code builds "Accept ₹X" (with the quote's id) and "No" (UX-DR8).
    assert flow(missing=(), quote=quote(price_paise=149900)).chips() == [
        PriceChip(type="price", quote_id=QUOTE_ID, label="Accept ₹1,499"),
        ActionChip(type="action", action="no", label="No"),
    ]


def test_the_team_button_is_added_once():
    # Behaviour: a refused Price hand-off adds "Talk to the team". The no-free-time reply has it already.
    team = ActionChip(type="action", action="talk_to_team", label="Talk to the team")
    assert flow(missing=(), quote=quote()).chips(offer_team=True)[-1] == team
    assert flow(missing=(), quote=quote(accepted=True)).chips(offer_team=True) == [team]


def test_no_price_chips_without_a_quote():
    # Behaviour: no quote yet, so no Price chip (code makes the quote first).
    assert flow(missing=(), quote=None).chips() == []


def test_no_price_chips_at_slot():
    # Behaviour: after an accept, the Price chips go away (Story 6.6 puts time chips there instead).
    chips = flow(missing=(), quote=quote(accepted=True)).chips()
    assert not any(isinstance(chip, PriceChip) for chip in chips)


def test_with_quote_gives_the_flow_that_follows():
    # Behaviour: after an accept or a new quote, the turn asks the new flow for the step and chips.
    before = flow(missing=(), quote=None)
    after = before.with_quote(quote(accepted=True))
    assert (before.step, after.step) == ("price", "slot")
    assert after.services == before.services


def test_prompt_blanks_never_hold_the_price():
    # Behaviour: the Price stays out of the prompt (AR-13).
    blanks = flow(missing=(), quote=quote(price_paise=149900)).prompt_blanks()
    assert "1499" not in str(blanks) and "1,499" not in str(blanks)


def test_save_drops_the_quote():
    # Behaviour (review fix): a save may change the Service, so the old quote no longer counts. settle.settle_tap
    # reads the quote again for the Service chosen now.
    after = flow(missing=("service_id",), quote=quote(accepted=True)).after_save([])
    assert after.quote is None
    assert after.step == "price"


def test_save_that_saved_nothing_keeps_the_quote():
    # Behaviour: a tool that saved nothing leaves the quote and the step as they were.
    before = flow(missing=(), quote=quote())
    assert before.after_save(None) == before


# ---------------------------------------------------------------- Slots and the Request (Story 6.6)
KOLKATA = ZoneInfo("Asia/Kolkata")


def slot_times(count: int) -> tuple[SlotTime, ...]:
    start = datetime(2026, 12, 9, 4, 30, tzinfo=UTC)
    return tuple(SlotTime(start + timedelta(hours=i), f"Slot {i}") for i in range(count))


def at_slot(times: tuple[SlotTime, ...]) -> BookingFlow:
    return flow(missing=(), quote=quote(accepted=True)).with_slots(times)


def slot_chip(time: SlotTime) -> SlotChip:
    return SlotChip(type="slot", starts_at=time.starts_at, label=time.label)


@pytest.mark.parametrize("state", ["requested", "confirmed", "completed"])
def test_requested_booking_is_sent_step(state):
    # Behaviour: once a Request is open (or confirmed), the team owns the job: step "sent", no chips.
    # A done job too (Story 9.3): "Thanks!" after it must not show a new Price.
    sent = flow(missing=(), quote=quote(accepted=True)).with_booking(state)
    assert sent.step == "sent"
    assert sent.with_slots(slot_times(2)).chips() == []


def test_expired_booking_is_not_sent():
    # Behaviour: an expired Request frees the chat; with the accepted quote it goes back to picking a time.
    assert flow(missing=(), quote=quote(accepted=True)).with_booking("expired").step == "slot"


def test_slot_chips_at_most_four_then_other_times():
    # Behaviour: 6 free times -> the first 4 as chips, then "Other times".
    times = slot_times(6)
    assert at_slot(times).chips() == [
        *[slot_chip(t) for t in times[:4]],
        ActionChip(type="action", action="other_times", label="Other times"),
    ]


def test_four_slots_no_other_times():
    times = slot_times(4)
    assert at_slot(times).chips() == [slot_chip(t) for t in times]


def test_no_slots_talk_to_team():
    # Behaviour: no free time at all -> only "Talk to the team".
    assert at_slot(()).chips() == [ActionChip(type="action", action="talk_to_team", label="Talk to the team")]


def test_slot_chips_cap_is_four():
    assert SLOT_CHIPS == 4


@pytest.mark.parametrize(
    ("starts_at", "label"),
    [
        (datetime(2026, 12, 8, 16, 30, tzinfo=KOLKATA), "Today 4:30 pm"),
        (datetime(2026, 12, 9, 10, 0, tzinfo=KOLKATA), "Tomorrow 10:00 am"),
        (datetime(2026, 12, 10, 12, 0, tzinfo=KOLKATA), "Thu 10 Dec, 12:00 pm"),
        (datetime(2026, 12, 8, 0, 30, tzinfo=KOLKATA), "Today 12:30 am"),
        # A UTC time is shown in the Business's time zone: 18:30Z on 8 Dec is 00:00 on 9 Dec in India.
        (datetime(2026, 12, 8, 18, 30, tzinfo=UTC), "Tomorrow 12:00 am"),
    ],
)
def test_slot_label(starts_at, label):
    # Behaviour: a short label a Customer can read, in the Business's own time zone.
    assert slot_label(starts_at, KOLKATA, date(2026, 12, 8)) == label


def test_free_times_blank():
    # Behaviour: the prompt knows only IF times are shown, never the times themselves.
    assert at_slot(slot_times(2)).prompt_blanks()["free_times"] == "shown as buttons"
    assert at_slot(()).prompt_blanks()["free_times"] == "none"


def test_free_times_blank_only_at_slot():
    # Regression (final review): times read at price, or kept after the request, are not on screen.
    # The prompt must not say "shown as buttons" there, or the AI asks the Customer to tap nothing.
    times = slot_times(2)
    at_price = flow(missing=(), quote=quote(accepted=False)).with_slots(times)
    sent = at_slot(times).with_booking("requested")
    assert at_price.prompt_blanks()["free_times"] == "none"
    assert sent.prompt_blanks()["free_times"] == "none"


# ---------------------------------------------------------------- a second booking (issue #125)
CLOSED_STATES = ["confirmed", "completed", "declined", "expired", "cancelled"]


@pytest.mark.parametrize("state", CLOSED_STATES)
def test_closed_booking_offers_new_booking(state):
    # Behaviour: once the last Booking is closed, the AI may start a new booking for another job.
    assert "start_new_booking" in flow(missing=(), quote=quote(accepted=True)).with_booking(state).allowed_tools


def test_open_request_offers_no_new_booking():
    # Behaviour: while a Request is open, the team decides first: one booking at a time.
    requested = flow(missing=(), quote=quote(accepted=True)).with_booking("requested")
    assert "start_new_booking" not in requested.allowed_tools
    assert "start_new_booking" not in flow(missing=()).allowed_tools  # no Booking at all


def test_new_round_goes_back_to_collect():
    # Behaviour: a new round forgets the old Booking and quote: the Agent collects the job again.
    sent = flow(missing=(), quote=quote(accepted=True)).with_booking("confirmed")
    fresh = sent.new_round(["problem", "service_id"])
    assert (fresh.step, fresh.booking_state, fresh.quote) == ("collect", None, None)
    assert fresh.missing == ("problem", "service_id")
    assert fresh.chips() == [FAN_CHIP]


def test_prompt_blank_new_booking():
    # Behaviour: the prompt says whether the AI may start a new booking now.
    assert flow(missing=()).with_booking("declined").prompt_blanks()["new_booking"] == "allowed"
    assert flow(missing=()).with_booking("requested").prompt_blanks()["new_booking"] == "not yet"
    assert flow(missing=()).prompt_blanks()["new_booking"] == "not needed"
