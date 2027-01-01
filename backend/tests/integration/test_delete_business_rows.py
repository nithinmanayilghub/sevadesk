# Story 8.2: each module deletes ONE Business's rows, for the demo reset.
# The key promise: the other Business keeps every row (multi-tenancy, AD-3).
# No test commits: closing the session rolls everything back.
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.integration.conftest import GOOD_PASSWORD, tenant_row_counts

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.accounts import service as accounts_service
from app.modules.accounts.models import User
from app.modules.assistant import service as assistant_service
from app.modules.assistant.models import SavedAnswer
from app.modules.bookings import service as bookings_service
from app.modules.business import service as business_service
from app.modules.business.models import Business
from app.modules.demo.data import SEED_BUSINESSES
from app.modules.demo.seed import seed_business
from app.modules.inbox import service as inbox_service
from app.modules.inbox.schemas import ChatSendIn, PhoneBookingIn
from app.modules.inbox.webchat import WebchatChannel


def _delete_all(session: Session) -> None:
    # The order the foreign keys need: rows that point at others go first.
    assistant_service.delete_business_rows(session)
    bookings_service.delete_business_rows(session)
    inbox_service.delete_business_rows(session)
    accounts_service.delete_business_rows(session)
    business_service.delete_business_rows(session)


def test_deletes_only_this_business(migrated_db):
    with Session(get_engine()) as session:
        solo = seed_business(session, SEED_BUSINESSES["solo"], GOOD_PASSWORD)
        team = seed_business(session, SEED_BUSINESSES["team"], GOOD_PASSWORD)
        for business in (solo, team):
            session.add(
                SavedAnswer(
                    business_id=business.business_id,
                    membership_id=business.owner.membership_id,
                    asked_at=datetime.now(UTC),
                    question="How many jobs?",
                    request={"topic": "completed_jobs"},
                    result={},
                )
            )
        session.flush()
        team_before = tenant_row_counts(session, team.business_id)

        with tenant_scope(solo.business_id):
            assert tenant_row_counts(session, solo.business_id)["saved_answers"] == 1
            # Give solo a chat and a phone Booking, so every kind of row exists.
            inbox_service.receive_message(
                session, WebchatChannel("t1"), ChatSendIn(body="Hi", client_message_id=uuid.uuid4()), "127.0.0.1"
            )
            actor = solo.owner
            service_id = solo.service_ids["AC service"]
            slot = bookings_service.list_free_slots(session, actor, service_id).slots[0]
            inbox_service.create_phone_booking(
                session,
                actor,
                PhoneBookingIn(
                    service_id=service_id, starts_at=slot.start, customer_name="Demo Asha", customer_phone="9000000001"
                ),
            )
            session.flush()
            assert tenant_row_counts(session, solo.business_id)["bookings"] == 1

            _delete_all(session)
        session.flush()

        assert all(count == 0 for count in tenant_row_counts(session, solo.business_id).values())
        assert session.get(Business, solo.business_id) is None
        assert session.scalar(select(User).where(User.email == "owner.solo@example.com")) is None
        assert tenant_row_counts(session, team.business_id) == team_before
