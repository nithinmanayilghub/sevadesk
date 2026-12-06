# The step engine (story 6.11): code, not the AI, works out what comes next in a booking chat,
# which tools the AI may ask for, and which chips go under the reply. Pure functions: no database.
import pytest

from app.modules.agent.steps import ALLOWED_TOOLS, ServiceFact, chips_for, current_step

FAN = ServiceFact("s1", "Fan repair")


def test_missing_details_mean_collect():
    # Behaviour: while any detail is missing, the Agent is still collecting.
    assert current_step(["phone"]) == "collect"


def test_no_missing_details_mean_price():
    # Behaviour: all five details saved -> the next step is the Price.
    assert current_step([]) == "price"


def test_collect_allows_save_and_hand_off_only():
    assert ALLOWED_TOOLS["collect"] == {"save_booking_details", "hand_off"}


@pytest.mark.parametrize("step", ["price", "slot", "sent"])
def test_later_steps_allow_hand_off_only(step):
    # Behaviour: after collecting, the AI can only hand off; code does the rest.
    assert ALLOWED_TOOLS[step] == {"hand_off"}


def test_service_chips_while_service_missing():
    assert chips_for("collect", ["service_id"], [FAN]) == [
        {"type": "service", "service_id": "s1", "label": "Fan repair"}
    ]


def test_no_chips_once_service_saved():
    assert chips_for("collect", ["phone"], [FAN]) == []


def test_no_chips_without_services():
    assert chips_for("collect", ["service_id"], []) == []


def test_no_chips_after_collect():
    assert chips_for("price", [], [FAN]) == []
