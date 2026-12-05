# Integration tests: the booking details the Agent collects for a chat (story 6.4, FR-16).
# inbox stores them: the phone on the Customer; name, address, problem, and Service on the
# Conversation. save_booking_details checks each field alone, and missing_booking_details says
# what the Agent must still ask for. The Agent calls these through its tools (agent/tools.py).
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import make_shop
from tests.integration.test_inbox_list import new_chat, set_state
from tests.integration.test_tenant_isolation import SERVICE

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.inbox import service as inbox_service
from app.modules.inbox.models import Conversation, Customer
from app.modules.inbox.schemas import BookingDetailsIn, BookingDetailsStatus

ALL_MISSING = ["name", "phone", "address", "problem", "service_id"]


def save(business_id: uuid.UUID, conversation_id: uuid.UUID, **fields) -> BookingDetailsStatus:
    """One tool call's save: its own transaction, inside the Business (as the Agent's job runs it)."""
    with tenant_scope(business_id), Session(get_engine()) as session, session.begin():
        return inbox_service.save_booking_details(session, conversation_id, BookingDetailsIn(**fields))


def missing(business_id: uuid.UUID, conversation_id: uuid.UUID) -> list[str]:
    with tenant_scope(business_id), Session(get_engine()) as session, session.begin():
        return inbox_service.missing_booking_details(session, conversation_id)


def chat_rows(conversation_id: uuid.UUID) -> tuple[Conversation, Customer]:
    with Session(get_engine()) as session:
        conversation = session.get(Conversation, conversation_id)
        return conversation, session.get(Customer, conversation.customer_id)


def test_new_chat_misses_all_five_details(sign_up_owner):
    # Behaviour: a new chat has none of the five details, in a fixed order.
    owner, business_id, _ = make_shop(sign_up_owner)
    assert missing(business_id, new_chat(business_id)) == ALL_MISSING


def test_saved_details_are_no_longer_missing(sign_up_owner):
    # Behaviour: saved fields drop out of "missing"; the Agent asks only for the rest (FR-16).
    owner, business_id, service_id = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    status = save(business_id, chat, address="Flat 4, MG Road", problem="AC leaks", service_id=str(service_id))
    assert status.saved == ["address", "problem", "service_id"]
    assert status.errors == {}
    assert status.missing == ["name", "phone"]
    assert missing(business_id, chat) == ["name", "phone"]


def test_invalid_phone_is_refused_then_valid_one_saves(sign_up_owner):
    # Behaviour: a wrong phone is refused with "ask again"; a right one is saved as +91 + 10 digits.
    owner, business_id, _ = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    bad = save(business_id, chat, phone="12345")
    assert bad.errors == {"phone": "Not a valid Indian mobile number. Ask the Customer again."}
    assert chat_rows(chat)[1].phone is None
    good = save(business_id, chat, phone="98765 43210")
    assert good.saved == ["phone"]
    assert chat_rows(chat)[1].phone == "+919876543210"


def test_devanagari_digits_are_accepted(sign_up_owner):
    # Behaviour: a phone typed in Hindi digits is the same number.
    owner, business_id, _ = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    assert save(business_id, chat, phone="९८७६५४३२१०").saved == ["phone"]
    assert chat_rows(chat)[1].phone == "+919876543210"


def test_blank_or_null_field_is_not_given(sign_up_owner):
    # Behaviour: "" or null means "not given": no error, nothing saved (the model must not loop).
    owner, business_id, _ = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    status = save(business_id, chat, name="  ", address=None, problem="")
    assert status == BookingDetailsStatus(saved=[], errors={}, missing=ALL_MISSING)


def test_bad_field_does_not_block_good_fields(sign_up_owner):
    # Behaviour: each field is checked alone; a bad Service id does not stop the address.
    owner, business_id, _ = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    status = save(business_id, chat, address="Flat 4", service_id="not-a-uuid")
    assert status.saved == ["address"]
    assert status.errors == {"service_id": "Not one of this Business's Services. Call list_services."}


def test_inactive_or_foreign_service_is_refused(sign_up_owner):
    # Behaviour: only an active Service of THIS Business can be chosen.
    owner, business_id, service_id = make_shop(sign_up_owner)
    other_owner, _, other_service_id = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    assert "service_id" in save(business_id, chat, service_id=str(other_service_id)).errors
    owner.put(f"/api/v1/services/{service_id}", json=SERVICE | {"is_active": False})
    assert "service_id" in save(business_id, chat, service_id=str(service_id)).errors


def test_deactivated_service_is_missing_again(sign_up_owner):
    # Behaviour: a Service turned off after it was chosen must be chosen again.
    owner, business_id, service_id = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    save(business_id, chat, service_id=str(service_id))
    owner.put(f"/api/v1/services/{service_id}", json=SERVICE | {"is_active": False})
    assert "service_id" in missing(business_id, chat)


def test_name_can_be_corrected_in_the_same_chat(sign_up_owner):
    # Behaviour: the Customer can fix a typo in their name; the newest one is kept.
    owner, business_id, _ = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    save(business_id, chat, name="Ashaa")
    save(business_id, chat, name="Asha")
    conversation, customer = chat_rows(chat)
    assert conversation.name == "Asha"
    assert customer.name == "Asha"  # a chat Customer with no phone yet takes the name too


def test_no_save_after_handoff(sign_up_owner):
    # Behaviour: once a person has the chat, the Agent's tools save nothing (FR-21).
    owner, business_id, _ = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    set_state(chat, "handoff")
    status = save(business_id, chat, address="Flat 4")
    assert status.saved == []
    assert status.errors == {"stop": "A person has this chat now. Do not save."}
    assert chat_rows(chat)[0].address is None


def test_saving_twice_is_idempotent(sign_up_owner):
    # Behaviour: the same save twice gives the same rows (a retried tool call is harmless).
    owner, business_id, _ = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    first = save(business_id, chat, phone="9876543210", address="Flat 4")
    second = save(business_id, chat, phone="9876543210", address="Flat 4")
    assert first == second
    with Session(get_engine()) as session:
        phones = session.scalars(select(Customer.phone).where(Customer.business_id == business_id)).all()
    assert phones == ["+919876543210"]
