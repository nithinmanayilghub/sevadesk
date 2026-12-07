# Integration test: the turn's facts are read in Transaction 1, through front doors (story 6.11,
# AR-13). The fixed clock is Monday (booking_helpers.NOW); the shop is closed on Sunday.
import pytest
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import fixed_clock, make_shop
from tests.integration.test_inbox_list import new_chat
from tests.integration.test_tenant_isolation import SERVICE

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.agent.ai import Turn
from app.modules.agent.context import read_facts
from app.modules.agent.flow import ServiceFact
from app.modules.inbox import service as inbox_service

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name


def test_read_facts_has_services_open_days_and_missing(sign_up_owner):
    owner, business_id, service_id = make_shop(sign_up_owner)
    chat = new_chat(business_id, body="Fan not working")
    with tenant_scope(business_id), Session(get_engine()) as session, session.begin():
        history = inbox_service.agent_history(session, chat, 1)
        facts = read_facts(session, chat, history)
    assert facts.turns == [Turn("customer", "Fan not working")]
    assert facts.flow.services == (ServiceFact(str(service_id), "Fan repair"),)
    assert [day for day, _ in facts.open_days] == ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    assert ("Mon", True) in facts.open_days and ("Sun", False) in facts.open_days
    assert facts.flow.missing == ("name", "phone", "address", "problem", "service_id")


def test_read_facts_skips_inactive_services(sign_up_owner):
    # Behaviour: only what the Business really offers now reaches the AI (FR-12).
    owner, business_id, service_id = make_shop(sign_up_owner)
    owner.put(f"/api/v1/services/{service_id}", json=SERVICE | {"is_active": False})
    chat = new_chat(business_id)
    with tenant_scope(business_id), Session(get_engine()) as session, session.begin():
        facts = read_facts(session, chat, inbox_service.agent_history(session, chat, 1))
    assert facts.flow.services == ()
