# A Customer's chat rows, locked in ONE order (AD-15). Used by inbox/service.py only.
#
# The order inside inbox: Customer rows -> their visitor tokens -> their Conversations, and only
# THEN a write. A Customer send (webchat.open_conversation) takes visitor token -> Conversation,
# so with this order a send can only queue behind us, never deadlock with us.
# (The capacity lock comes before all of this: the caller runs inside a bookings callback.)
#
# Why one module: Story 6.4's CI found a deadlock. A caller set a new phone (a unique-key write,
# which blocks a send's foreign-key check) BEFORE it locked the tokens and Conversations. Now:
# - lock_customer() locks the Customer row and gives a LockedCustomer. It can only READ.
# - LockedCustomer.lock_chats() takes the rest of the locks and gives LockedChats, the ONLY
#   object that can write. So a write before the locks cannot be written at all.
# A code guard (tests/unit/test_customer_chat_locks_guard.py) keeps the repository calls that
# take these locks private to this file.
import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.versions import mark_conversation_changed
from app.modules.bookings.schemas import CustomerMove
from app.modules.inbox.models import Conversation, Customer, Message, VisitorToken
from app.modules.inbox.repository import (
    ConversationRepository,
    CustomerRepository,
    MessageRepository,
    VisitorTokenRepository,
)


def lock_customer(session: Session, customer_id: uuid.UUID) -> LockedCustomer | None:
    """Lock one Customer row (FOR NO KEY UPDATE). None: missing, deleted, or another Business's."""
    customer = CustomerRepository(session).lock(customer_id)
    return None if customer is None else LockedCustomer(session, customer)


@dataclass
class LockedCustomer:
    """Step 1: the Customer row is locked. Read it, decide, then call lock_chats(). No writes here."""

    session: Session
    customer: Customer

    def lock_chats(self, other_customer_id: uuid.UUID | None = None) -> LockedChats:
        """Step 2: lock the other Customer (if any), then this Customer's visitor tokens, then
        their Conversations, in that order. Returns the only object that may write them."""
        other = CustomerRepository(self.session).lock(other_customer_id) if other_customer_id else None
        conversations = ConversationRepository(self.session)
        # A token's Conversations always belong to ONE Customer (open_conversation makes the
        # Customer and the Conversation together), so these tokens are nobody else's.
        token_ids = conversations.visitor_token_ids_of(self.customer.id)
        VisitorTokenRepository(self.session).lock_ids(token_ids)  # lock 1, like a send
        conversation_ids = conversations.lock_for_customer(self.customer.id)  # lock 2, like a send
        return LockedChats(self.session, self.customer, other, token_ids, conversation_ids)


@dataclass
class LockedChats:
    """Step 3: every lock is held. The writes on a Customer's chat rows live here."""

    session: Session
    customer: Customer
    other: Customer | None  # locked in step 2, or None (not asked for, or gone)
    token_ids: list[uuid.UUID]
    conversation_ids: list[uuid.UUID]

    def set_phone(self, phone: str) -> None:
        """Give this Customer a phone (a unique-key write: safe now, the chats are locked)."""
        self.customer.phone = phone

    def move_to_other(self) -> CustomerMove:
        """Give every Conversation to the other Customer (story 6.4, option A). Keeps the other's
        stored name. Returns the move, so bookings can move the Bookings too. The caller then
        calls delete_moved_customer()."""
        assert self.other is not None, "lock_chats(other_customer_id) must lock the other Customer"
        ConversationRepository(self.session).move_to_customer(self.customer.id, self.other.id)
        self.other.name = self.other.name or self.customer.name  # never overwrite a stored name
        return CustomerMove(from_customer_id=self.customer.id, to_customer_id=self.other.id)

    def delete_moved_customer(self) -> None:
        """After move_to_other() and the Booking move: nothing points at this Customer, so delete it."""
        self.session.flush()  # the moves first, so no foreign key still points here
        CustomerRepository(self.session).delete_where(Customer.id == self.customer.id)

    def delete_all(self) -> int:
        """Delete this Customer, their Messages, Conversations, and visitor tokens (story 4.5).
        Children first, parent last: each foreign key still points at a row that exists.
        Returns how many Messages went."""
        messages = MessageRepository(self.session).delete_where(Message.conversation_id.in_(self.conversation_ids))
        ConversationRepository(self.session).delete_where(Conversation.id.in_(self.conversation_ids))
        VisitorTokenRepository(self.session).delete_where(VisitorToken.id.in_(self.token_ids))
        CustomerRepository(self.session).delete_where(Customer.id == self.customer.id)
        # Open Chat Pages and Inbox screens: their next poll must not say "no change" (AD-7).
        for conversation_id in self.conversation_ids:
            mark_conversation_changed(self.session, conversation_id)
        return messages
