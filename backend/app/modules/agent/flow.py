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
import uuid
from dataclasses import dataclass, replace
from typing import Literal

from app.modules.bookings.schemas import QuoteOut
from app.modules.inbox.schemas import ActionChip, ChatAction, PriceChip, ServiceChip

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

    service_id: uuid.UUID
    name: str


@dataclass(frozen=True)
class BookingFlow:
    """Where one booking chat stands. Frozen: a change makes a new flow (after_save).

    missing: the booking details still to collect, names only, in inbox's order.
    services: the Business's active Services (for the Service chips and the prompt).
    quote: the open Price quote for the chosen Service, or None (Story 6.5). It feeds the step
      and the Price chip only, never the prompt: the model never sees the Price (AR-13)."""

    missing: tuple[str, ...]
    services: tuple[ServiceFact, ...]
    quote: QuoteOut | None = None

    @property
    def step(self) -> Step:
        # Missing details come first: a Service turned off after an accept is missing again.
        # Story 6.6 adds the Booking Request fact that leads to sent.
        if self.missing:
            return "collect"
        if self.quote is None or not self.quote.accepted:
            return "price"
        return "slot"

    @property
    def allowed_tools(self) -> frozenset[str]:
        """The tool names the AI may ask for now."""
        return ALLOWED_TOOLS[self.step]

    def chips(self) -> list[ChatAction]:
        """The chips (tap buttons) under the reply. Built by code, never by the AI (UX-DR9).

        - collect, Service still missing: one chip per Service. No Services -> no chips.
        - price, with a quote: "Accept ₹X" (carries the quote id) and "No" (UX-DR8). A tap sends
          only which chip; inbox copies this chip back from the saved reply (AR-13).
        - anything else: no chips."""
        if self.step == "collect" and "service_id" in self.missing:
            return [ServiceChip(type="service", service_id=s.service_id, label=s.name) for s in self.services]
        if self.step == "price" and self.quote is not None:
            return [
                PriceChip(
                    type="price",
                    quote_id=self.quote.quote_id,
                    label=f"Accept {format_rupees(self.quote.price_paise)}",
                ),
                ActionChip(type="action", action="no", label="No"),
            ]
        return []

    def after_save(self, missing: list[str] | None) -> BookingFlow:
        """The flow after a save. missing: the save's REAL missing list; None = nothing was saved,
        so nothing changes (story 6.11: the reply must match what really happened).
        A save also drops the quote: it may have changed the Service, and a quote belongs to one
        Service. The turn then reads the quote again for the Service chosen now (settle_quote)."""
        return self if missing is None else replace(self, missing=tuple(missing), quote=None)

    def with_quote(self, quote: QuoteOut | None) -> BookingFlow:
        """The flow after code made or accepted a quote (Story 6.5)."""
        return replace(self, quote=quote)

    def prompt_blanks(self) -> dict[str, str]:
        """The flow's blanks in the reply prompt (context.system_prompt adds the Business facts).
        Service ids and names only: never a Price (AD-8)."""
        services = "\n".join(f"- {s.service_id}: {s.name}" for s in self.services)
        return {
            "step": self.step,
            "missing_details": ", ".join(self.missing) or "none",
            "services": ("\n" + services) if services else "none (do not ask which Service)",
        }


def format_rupees(paise: int) -> str:
    """Money the Indian way: ₹1,499 and ₹1,00,000 (last 3 digits, then groups of 2).

    No ".00" for whole rupees, like the frontend's formatRupees (frontend/src/lib/money.ts)."""
    rupees, rest = divmod(paise, 100)
    digits = str(rupees)
    head, groups = digits[:-3], [digits[-3:]]
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    text = "₹" + ",".join(groups)
    return text if rest == 0 else f"{text}.{rest:02d}"
