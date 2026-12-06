# The step engine (story 6.11, AD-8): CODE decides what comes next in a booking chat; the AI only
# words it. A "step" is where the chat is in the booking flow:
#   collect -> details are still missing (name, phone, address, problem, Service)
#   price   -> all details saved; next the Customer sees and accepts a Price (Story 6.5)
#   slot    -> Price accepted; next the Customer picks a time (Story 6.6)
#   sent    -> a Booking Request is open; the team confirms it (Story 6.6)
#
# The step is DERIVED from saved data each turn, never stored (like reply_pending, AD-7): no column
# to keep in sync, no migration. Pure functions here: no database, so tests are fast and simple.
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

Step = Literal["collect", "price", "slot", "sent"]

# Which tools the AI may ask for at each step (AR-13). The turn offers only these, and run_tool
# refuses any other. hand_off is always allowed: the Customer may ask for a person at any time.
ALLOWED_TOOLS: dict[Step, frozenset[str]] = {
    "collect": frozenset({"save_booking_details", "hand_off"}),
    "price": frozenset({"hand_off"}),
    "slot": frozenset({"hand_off"}),
    "sent": frozenset({"hand_off"}),
}


@dataclass(frozen=True)
class ServiceFact:
    """One active Service, as the Agent may know it: id and name. Never a Price (AD-8)."""

    service_id: str
    name: str


def current_step(missing: Sequence[str]) -> Step:
    """The chat's step, from the booking details still missing.

    Only collect and price can happen today: Stories 6.5 and 6.6 add the quote and Booking facts
    that lead to slot and sent."""
    return "collect" if missing else "price"


def chips_for(step: Step, missing: Sequence[str], services: Sequence[ServiceFact]) -> list[dict[str, str]]:
    """The chips (tap buttons) under the reply. Built by code, never by the AI (UX-DR9).

    Service chips only while collecting and the Service is still missing. No Services -> no chips."""
    if step != "collect" or "service_id" not in missing:
        return []
    return [{"type": "service", "service_id": s.service_id, "label": s.name} for s in services]
