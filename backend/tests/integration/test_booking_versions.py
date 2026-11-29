# A Booking change on a chat bumps that Conversation's version counter (AD-7, core/versions.py).
#
# Why: an open Chat Page or Inbox thread asks "anything new?" with its cursor's version. The
# same version means "no change" from Redis alone. So every write that changes what a poll
# can show must bump the number, or the page keeps an old picture. A Booking made from a chat,
# or a cancel/complete of it, is such a write.
import uuid

import pytest
from tests.integration.booking_helpers import MON_10, fixed_clock, make_shop
from tests.integration.test_inbox_list import new_chat
from tests.integration.test_phone_booking import chat_url

from app.core.redis_client import get_redis
from app.core.versions import version_key

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name


def _version(business_id: uuid.UUID, conversation_id: uuid.UUID) -> int:
    return int(get_redis().get(version_key(business_id, conversation_id)))


def _book_from_chat(owner, conversation_id: uuid.UUID, service_id: uuid.UUID) -> str:
    body = {"service_id": str(service_id), "starts_at": MON_10.isoformat()}
    response = owner.post(chat_url(conversation_id), json=body)
    assert response.status_code == 201, response.text
    return response.json()["booking_id"]


def test_booking_from_a_chat_bumps_its_version(sign_up_owner):
    # Behaviour: after a Booking is made from a chat, that chat's version is higher.
    owner, business_id, service_id = make_shop(sign_up_owner)
    conversation_id = new_chat(business_id)  # the Customer's Message already set a version
    before = _version(business_id, conversation_id)

    _book_from_chat(owner, conversation_id, service_id)

    assert _version(business_id, conversation_id) > before


@pytest.mark.parametrize("action", ["cancel", "complete"])
def test_state_change_of_a_chat_booking_bumps_its_version(sign_up_owner, action):
    # Behaviour: cancelling or completing a chat's Booking bumps that chat's version too.
    owner, business_id, service_id = make_shop(sign_up_owner)
    conversation_id = new_chat(business_id)
    booking_id = _book_from_chat(owner, conversation_id, service_id)
    before = _version(business_id, conversation_id)

    assert owner.post(f"/api/v1/bookings/{booking_id}/{action}").status_code == 200

    assert _version(business_id, conversation_id) > before
