# The booking flow (story 6.11, AD-8; deepened in the 2026-12-07 refactor): CODE decides where a
# booking chat stands and what comes next; the AI only words it. A "step" is where the chat is:
#   collect -> details are still missing (name, phone, address, problem, Service)
#   price   -> all details saved; next the Customer sees and accepts a Price (Story 6.5)
#   slot    -> Price accepted; next the Customer picks a time (Story 6.6)
#   sent    -> a Booking Request is open; the team confirms it (Story 6.6)
#
# ONE module owns this concept. A turn builds a BookingFlow once from its facts, then ASKS it for
# everything the step decides: the step, the tools the AI may use, the chips under the reply, and
# the step words for the prompt. After a save, after_save() gives the flow that follows. So a new
# fact (a quote in Story 6.5, a Booking Request in 6.6) changes this file, not every caller.
#
# The step is DERIVED from saved data each turn, never stored (like reply_pending, AD-7): no column
# to keep in sync, no migration. Pure code here: no database, so tests are fast and simple.
from dataclasses import dataclass, replace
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


@dataclass(frozen=True)
class BookingFlow:
    """Where one booking chat stands. Frozen: a change makes a new flow (after_save).

    missing: the booking details still to collect, names only, in inbox's order.
    services: the Business's active Services (for the Service chips and the prompt)."""

    missing: tuple[str, ...]
    services: tuple[ServiceFact, ...]

    @property
    def step(self) -> Step:
        # Only collect and price can happen today: Stories 6.5 and 6.6 add the quote and Booking
        # facts that lead to slot and sent.
        return "collect" if self.missing else "price"

    @property
    def allowed_tools(self) -> frozenset[str]:
        """The tool names the AI may ask for now."""
        return ALLOWED_TOOLS[self.step]

    def chips(self) -> list[dict[str, str]]:
        """The chips (tap buttons) under the reply. Built by code, never by the AI (UX-DR9).

        Service chips only while collecting and the Service is still missing. No Services -> no chips."""
        if self.step != "collect" or "service_id" not in self.missing:
            return []
        return [{"type": "service", "service_id": s.service_id, "label": s.name} for s in self.services]

    def after_save(self, missing: list[str] | None) -> BookingFlow:
        """The flow after a save. missing: the save's REAL missing list; None = nothing was saved,
        so nothing changes (story 6.11: the reply must match what really happened)."""
        return self if missing is None else replace(self, missing=tuple(missing))

    def prompt_blanks(self) -> dict[str, str]:
        """The flow's blanks in the reply prompt (context.system_prompt adds the Business facts).
        Service ids and names only: never a Price (AD-8)."""
        services = "\n".join(f"- {s.service_id}: {s.name}" for s in self.services)
        return {
            "step": self.step,
            "missing_details": ", ".join(self.missing) or "none",
            "services": ("\n" + services) if services else "none (do not ask which Service)",
        }
