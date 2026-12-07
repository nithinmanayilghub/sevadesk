# The booking flow (stories 6.11, refactor 2026-12-07): code, not the AI, works out where a booking
# chat stands, which tools the AI may ask for, which chips go under the reply, and the step words
# for the prompt. Tested only through BookingFlow's interface. Pure: no database.
import pytest

from app.modules.agent.flow import ALLOWED_TOOLS, BookingFlow, ServiceFact

FAN = ServiceFact("s1", "Fan repair")
ALL_MISSING = ("name", "phone", "address", "problem", "service_id")


def flow(missing=("phone",), services=(FAN,)) -> BookingFlow:
    return BookingFlow(missing=tuple(missing), services=tuple(services))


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
    assert flow(missing=("service_id",)).chips() == [{"type": "service", "service_id": "s1", "label": "Fan repair"}]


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
    assert after.chips() == [{"type": "service", "service_id": "s1", "label": "Fan repair"}]


def test_prompt_blanks_list_step_missing_and_services_without_price():
    assert flow(missing=("phone", "address")).prompt_blanks() == {
        "step": "collect",
        "missing_details": "phone, address",
        "services": "\n- s1: Fan repair",
    }


def test_prompt_blanks_when_nothing_missing_and_no_services():
    assert flow(missing=(), services=()).prompt_blanks() == {
        "step": "price",
        "missing_details": "none",
        "services": "none (do not ask which Service)",
    }
