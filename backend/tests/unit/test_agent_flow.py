# The booking flow (stories 6.11, refactor 2026-12-07): code, not the AI, works out where a booking
# chat stands, which tools the AI may ask for, which chips go under the reply, and the step words
# for the prompt. Tested only through BookingFlow's interface. Pure: no database.
import uuid
from datetime import UTC, datetime

import pytest

from app.modules.agent.flow import ALLOWED_TOOLS, BookingFlow, ServiceFact, format_rupees
from app.modules.bookings.schemas import QuoteOut
from app.modules.inbox.schemas import ActionChip, PriceChip, ServiceChip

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
        "missing_details": "phone, address",
        "services": f"\n- {SERVICE_ID}: Fan repair",
    }


def test_prompt_blanks_when_nothing_missing_and_no_services():
    assert flow(missing=(), services=()).prompt_blanks() == {
        "step": "price",
        "missing_details": "none",
        "services": "none (do not ask which Service)",
    }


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


def test_no_price_chips_without_a_quote():
    # Behaviour: no quote yet, so no Price chip (code makes the quote first).
    assert flow(missing=(), quote=None).chips() == []


def test_no_price_chips_at_slot():
    # Behaviour: after an accept, the Price chips go away.
    assert flow(missing=(), quote=quote(accepted=True)).chips() == []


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


@pytest.mark.parametrize(
    ("paise", "text"),
    [(49900, "₹499"), (149900, "₹1,499"), (10000000, "₹1,00,000"), (49950, "₹499.50"), (12345678900, "₹12,34,56,789")],
)
def test_format_rupees(paise, text):
    # Behaviour: Indian digit groups (last 3, then 2s), no ".00" for whole rupees.
    assert format_rupees(paise) == text


def test_save_drops_the_quote():
    # Behaviour (review fix): a save may change the Service, so the old quote no longer counts. settle_quote
    # reads the quote again for the Service chosen now.
    after = flow(missing=("service_id",), quote=quote(accepted=True)).after_save([])
    assert after.quote is None
    assert after.step == "price"


def test_save_that_saved_nothing_keeps_the_quote():
    # Behaviour: a tool that saved nothing leaves the quote and the step as they were.
    before = flow(missing=(), quote=quote())
    assert before.after_save(None) == before
