# Lock order for the Agent's phone link (story 6.4, AR-23, AD-15).
#
# The rule: every flow that changes which Customer owns what takes the capacity lock FIRST
# (phone-in booking, Customer delete, and now the phone link). Then no two flows can take the
# same locks in opposite orders, so they wait in line and never deadlock.
# Test 1 checks the order of the SQL statements. Test 2 runs the link, a Customer send, and an
# Owner delete at the same moment and checks that nothing breaks.
import threading

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import fixed_clock, make_shop, owner_actor
from tests.integration.test_booking_details import PHONE, known_customer, save
from tests.integration.test_inbox_list import new_chat
from tests.integration.test_inbox_service import send

from app.core.db import get_engine
from app.core.errors import NotFound
from app.core.tenancy import tenant_scope
from app.core.tokens import new_token
from app.modules.inbox import service as inbox_service
from app.modules.inbox.models import Conversation, Customer

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name


def test_phone_link_takes_the_capacity_lock_before_touching_customers(sign_up_owner):
    owner, business_id, _ = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    statements: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", record)
    try:
        save(business_id, chat, phone=PHONE)
    finally:
        event.remove(engine, "before_cursor_execute", record)  # never leak into other tests
    lock = next(i for i, sql in enumerate(statements) if "pg_advisory_xact_lock" in sql)
    customers = next(i for i, sql in enumerate(statements) if "FROM customers" in sql)
    assert lock < customers, "the phone link touched customers before it took the capacity lock"


def test_new_phone_locks_the_chat_before_writing_the_phone(sign_up_owner):
    # Behaviour: setting a phone changes a unique key, which blocks a send's foreign-key check.
    # So the link must lock this chat's visitor token and Conversations BEFORE it writes the
    # phone, like the move does. Then a send queues behind the link instead of deadlocking.
    owner, business_id, _ = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    statements: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", record)
    try:
        assert save(business_id, chat, phone=PHONE).saved == ["phone"]
    finally:
        event.remove(engine, "before_cursor_execute", record)  # never leak into other tests
    chat_lock = next(i for i, sql in enumerate(statements) if "FROM conversations" in sql and "FOR UPDATE" in sql)
    phone_write = next(i for i, sql in enumerate(statements) if sql.startswith("UPDATE customers"))
    assert chat_lock < phone_write, "the link wrote the phone before it locked the chat"


def test_phone_link_races_send_and_delete(sign_up_owner):
    # Behaviour: link + send + delete at once -> no deadlock, no foreign-key error, a clean end.
    owner, business_id, service_id = make_shop(sign_up_owner)
    known = known_customer(owner, service_id)
    token = new_token()
    chat = new_chat(business_id, token=token)
    start = threading.Barrier(3)
    errors: list[BaseException] = []

    def run(work):
        start.wait()
        try:
            work()
        except NotFound:
            pass  # the delete came first: the chat or Customer is gone, which is a fine end
        except BaseException as error:  # anything else (deadlock, FK error) fails the test
            errors.append(error)

    def delete():
        with tenant_scope(business_id), Session(get_engine()) as session, session.begin():
            inbox_service.delete_customer(session, owner_actor(business_id), known)

    threads = [
        threading.Thread(target=run, args=(lambda: save(business_id, chat, phone=PHONE),)),
        threading.Thread(target=run, args=(lambda: send(business_id, token, "Still there?"),)),
        threading.Thread(target=run, args=(delete,)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert errors == []
    # No half move: no chat Customer is left with no phone and no chat. (The foreign keys
    # already make sure that every chat points at a Customer that exists.)
    with Session(get_engine()) as session:
        has_chat = select(Conversation.id).where(Conversation.customer_id == Customer.id).exists()
        empty = select(Customer.id).where(Customer.business_id == business_id, Customer.phone.is_(None), ~has_chat)
        assert session.scalars(empty).all() == []
