# Code guard (AD-15): a Customer's chat rows are locked in ONE module, inbox/customer_chats.py.
# Order: Customer rows -> visitor tokens -> Conversations, and only THEN a write. A send takes
# visitor token -> Conversation, so with this order it can only queue behind us.
# Story 6.4's CI found a deadlock when a caller wrote before it took these locks. Now the
# repository calls that take or need these locks are private to that one module, so a new
# caller cannot build the order by hand (or get it wrong).
#
# These tests read the source code (they do not run it). Tests are not scanned.
from tests.unit.test_capacity_writer_guard import _all_callers

MODULE = "app/modules/inbox/customer_chats.py"


def test_only_customer_chats_locks_a_customers_chats():
    for called in ("visitor_token_ids_of", "lock_ids", "lock_for_customer", "move_to_customer"):
        files = {file for file, _ in _all_callers(called)}
        assert files == {MODULE}, f"{called} is called outside {MODULE}: {files}"
