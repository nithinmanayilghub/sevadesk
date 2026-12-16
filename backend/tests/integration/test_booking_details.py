# Integration tests: the booking details the Agent collects for a chat (story 6.4, FR-16).
# inbox stores them: the phone on the Customer; name, address, problem, and Service on the
# Conversation. save_booking_details checks each field alone, and booking_details().missing says
# what the Agent must still ask for. The Agent calls these through its tools (agent/tools.py).
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import HOUR, MON_10, fixed_clock, make_shop, owner_actor
from tests.integration.test_inbox_list import new_chat, set_state
from tests.integration.test_inbox_service import bodies
from tests.integration.test_phone_booking import PHONE, PHONE_URL, bookings, chat_url, phone_body
from tests.integration.test_tenant_isolation import SERVICE

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.core.tokens import new_token
from app.modules.inbox import agent_chat
from app.modules.inbox import service as inbox_service
from app.modules.inbox.agent_chat import ChatTaken
from app.modules.inbox.models import Conversation, Customer
from app.modules.inbox.schemas import DETAIL_FIELDS, BookingDetailsIn, BookingDetailsStatus

__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name
ALL_MISSING = ["name", "phone", "address", "problem", "service_id"]


def save(business_id: uuid.UUID, conversation_id: uuid.UUID, **fields) -> BookingDetailsStatus:
    """One tool call's save: its own transaction, inside the Business (as the Agent's job runs it)."""
    with tenant_scope(business_id), Session(get_engine()) as session, session.begin():
        return agent_chat.save_booking_details(session, conversation_id, BookingDetailsIn(**fields))


def missing(business_id: uuid.UUID, conversation_id: uuid.UUID) -> list[str]:
    with tenant_scope(business_id), Session(get_engine()) as session, session.begin():
        return agent_chat.booking_details(session, conversation_id).missing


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
    assert status.errors == {
        "service_id": "Not one of this Business's Services. Use a service_id from the Services list."
    }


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
    with pytest.raises(ChatTaken):
        save(business_id, chat, address="Flat 4")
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


# ---------------------------------------------------------------- a known phone (story 6.4 Task 6, AR-10)
# The Owner phoned-in this person before, so a Customer with this phone exists. The chat then
# joins that Customer (Owner's view only). A chat can set its phone ONCE, and never changes or
# merges a Customer that already has a phone.


def known_customer(owner, service_id, phone: str = PHONE, start=MON_10) -> uuid.UUID:
    """A Customer the Owner booked by phone. Returns its id."""
    response = owner.post(PHONE_URL, json=phone_body(service_id, start=start, customer_phone=phone))
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["customer_id"])


def customer_ids(business_id: uuid.UUID) -> set[uuid.UUID]:
    with Session(get_engine()) as session:
        return set(session.scalars(select(Customer.id).where(Customer.business_id == business_id)))


@pytest.mark.usefixtures("fixed_clock")
def test_known_phone_moves_chat_to_existing_customer(sign_up_owner):
    # Behaviour: the chat now belongs to the Customer who has this phone; the empty one is gone.
    owner, business_id, service_id = make_shop(sign_up_owner)
    known = known_customer(owner, service_id)
    chat = new_chat(business_id)
    fresh = chat_rows(chat)[1].id
    assert save(business_id, chat, phone=PHONE).saved == ["phone"]
    assert chat_rows(chat)[0].customer_id == known
    assert fresh not in customer_ids(business_id)


@pytest.mark.usefixtures("fixed_clock")
def test_known_and_new_phone_look_the_same(sign_up_owner):
    # Behaviour: the Agent (and so the visitor) cannot tell a known phone from a new one (AR-10).
    owner, business_id, service_id = make_shop(sign_up_owner)
    known_customer(owner, service_id)  # "Asha", with a stored name
    known_status = save(business_id, new_chat(business_id), phone=PHONE)
    new_status = save(business_id, new_chat(business_id), phone="9123456789")
    assert known_status == new_status
    assert "name" in known_status.missing  # the stored name never counts for this chat


@pytest.mark.usefixtures("fixed_clock")
def test_move_carries_bookings_and_deletes_empty_customer(sign_up_owner):
    # Behaviour: a Booking the team made for the chat Customer moves with the chat (no FK error).
    owner, business_id, service_id = make_shop(sign_up_owner)
    known = known_customer(owner, service_id)
    chat = new_chat(business_id)
    body = {"service_id": str(service_id), "starts_at": (MON_10 + HOUR).isoformat()}
    assert owner.post(chat_url(chat), json=body).status_code == 201
    save(business_id, chat, phone=PHONE)
    assert {booking.customer_id for booking in bookings(business_id)} == {known}
    assert customer_ids(business_id) == {known}


@pytest.mark.usefixtures("fixed_clock")
def test_second_phone_never_overwrites_known_customer(sign_up_owner):
    # Behaviour: after the link, another phone is refused; the known Customer keeps its phone.
    owner, business_id, service_id = make_shop(sign_up_owner)
    known_customer(owner, service_id)
    chat = new_chat(business_id)
    save(business_id, chat, phone=PHONE)
    status = save(business_id, chat, phone="9123456789")
    assert status.errors == {"phone": agent_chat.PHONE_ALREADY_SET}
    assert chat_rows(chat)[1].phone == "+919876543210"


@pytest.mark.usefixtures("fixed_clock")
def test_second_phone_never_merges_two_customers(sign_up_owner):
    # Behaviour: a chat linked to X cannot pull X into Y by typing Y's phone.
    owner, business_id, service_id = make_shop(sign_up_owner)
    x = known_customer(owner, service_id)
    y = known_customer(owner, service_id, phone="9123456789", start=MON_10 + HOUR)
    chat = new_chat(business_id)
    save(business_id, chat, phone=PHONE)
    assert save(business_id, chat, phone="9123456789").errors == {"phone": agent_chat.PHONE_ALREADY_SET}
    assert {x, y} <= customer_ids(business_id)
    assert chat_rows(chat)[0].customer_id == x


def test_same_phone_from_two_browsers_links_but_each_visitor_sees_own_chat(sign_up_owner):
    # Behaviour: the Owner sees one Customer with two chats; each browser sees only its own chat.
    owner, business_id, _ = make_shop(sign_up_owner)
    token_a, token_b = new_token(), new_token()
    chat_a = new_chat(business_id, "AC leaks", token=token_a)
    chat_b = new_chat(business_id, "Fan noisy", token=token_b)
    save(business_id, chat_a, phone=PHONE)
    save(business_id, chat_b, phone=PHONE)
    assert chat_rows(chat_a)[0].customer_id == chat_rows(chat_b)[0].customer_id
    with tenant_scope(business_id), Session(get_engine()) as session:
        assert inbox_service.customer_details(session, owner_actor(business_id), chat_a).conversation_count == 2
    assert bodies(business_id, token_a) == ["AC leaks"]
    assert bodies(business_id, token_b) == ["Fan noisy"]


def test_owner_delete_after_move_deletes_both_chats(sign_up_owner):
    # Behaviour: the DPDP delete of the linked Customer removes every chat now linked to it.
    owner, business_id, _ = make_shop(sign_up_owner)
    chat_a, chat_b = new_chat(business_id), new_chat(business_id)
    save(business_id, chat_a, phone=PHONE)
    save(business_id, chat_b, phone=PHONE)
    linked = chat_rows(chat_a)[0].customer_id
    with tenant_scope(business_id), Session(get_engine()) as session, session.begin():
        inbox_service.delete_customer(session, owner_actor(business_id), linked)
    with Session(get_engine()) as session:
        assert session.get(Conversation, chat_a) is None
        assert session.get(Conversation, chat_b) is None


@pytest.mark.usefixtures("fixed_clock")
@pytest.mark.parametrize("phone_is_known", [False, True])
def test_take_over_during_phone_save_undoes_the_phone(sign_up_owner, monkeypatch, phone_is_known):
    # Behaviour: a person takes the chat AFTER the first state check but before the locked one.
    # The phone (or the move to the known Customer) is undone, and nothing is saved (FR-21).
    owner, business_id, service_id = make_shop(sign_up_owner)
    if phone_is_known:
        known_customer(owner, service_id)
    chat = new_chat(business_id)
    before = customer_ids(business_id)
    real_save_phone = agent_chat._save_phone

    def take_over_first(*arguments):
        set_state(chat, "handoff")  # the Take over, committed in its own transaction
        return real_save_phone(*arguments)

    monkeypatch.setattr(agent_chat, "_save_phone", take_over_first)
    with pytest.raises(ChatTaken):
        save(business_id, chat, phone=PHONE, address="Flat 4")
    conversation, customer = chat_rows(chat)
    assert customer.phone is None
    assert conversation.address is None
    assert customer_ids(business_id) == before  # no move, no delete


@pytest.mark.usefixtures("fixed_clock")
def test_phone_saved_by_an_overlapping_job_is_not_an_error(sign_up_owner, monkeypatch):
    # Behaviour: two jobs for one chat save the same known phone. The first moves the chat to the
    # known Customer. The second reads the chat's Customer again under the lock, so it sees the
    # move and reports "saved", not "a person has this chat".
    owner, business_id, service_id = make_shop(sign_up_owner)
    known_id = known_customer(owner, service_id)
    chat = new_chat(business_id)
    real_link = inbox_service.bookings_service.link_customer_phone
    other_job_ran: list[bool] = []

    def other_job_first(session, link):
        if not other_job_ran:
            other_job_ran.append(True)
            assert save(business_id, chat, phone=PHONE).saved == ["phone"]  # the other job, committed
        return real_link(session, link)

    monkeypatch.setattr(inbox_service.bookings_service, "link_customer_phone", other_job_first)
    status = save(business_id, chat, phone=PHONE)
    assert status.saved == ["phone"]
    assert status.errors == {}
    assert chat_rows(chat)[1].id == known_id


def test_booking_details_reads_the_chosen_service_and_what_is_missing(sign_up_owner):
    # Behaviour (Story 6.5, 2026-12-16 refactor): ONE read tells the Agent the chosen Service (None
    # before a choice) and the details still missing, in DETAIL_FIELDS order.
    _, business_id, service_id = make_shop(sign_up_owner)
    chat = new_chat(business_id)

    def details() -> agent_chat.ChatDetails:
        with Session(get_engine()) as session, tenant_scope(business_id):
            return agent_chat.booking_details(session, chat)

    assert details() == agent_chat.ChatDetails(service_id=None, missing=list(DETAIL_FIELDS))
    save(business_id, chat, service_id=str(service_id))
    after = details()
    assert after.service_id == service_id
    assert "service_id" not in after.missing
