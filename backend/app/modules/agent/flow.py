# The booking flow (story 6.11, AD-8; deepened in the 2026-12-07 refactor): CODE decides where a
# booking chat stands and what comes next; the AI only words it. A "step" is where the chat is:
#   collect -> details are still missing (name, phone, address, problem, Service)
#   price   -> all details saved; next the Customer sees and accepts a Price (Story 6.5)
#   slot    -> Price accepted; next the Customer picks a time (Story 6.6)
#   sent    -> a Booking Request is open (or confirmed); the team owns the job (Story 6.6).
#              Checked FIRST: a sent chat stays sent even if a detail changes later.
#
# A chat may hold more than one job (issue #125). Once its newest Booking is closed (confirmed,
# declined, expired, ...), the AI may call start_new_booking: code clears the job details and
# starts a new "booking round", and the flow goes back to collect (new_round). Bookings and quotes
# from an older round are never read into the flow (agent/context.py read_flow).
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
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from app.modules.bookings.schemas import BookingState, JobProgress, QuoteOut
from app.modules.bookings.service import MONTHS, WEEKDAYS, clock_text
from app.modules.inbox.schemas import ActionChip, ChatAction, PriceChip, ServiceChip, SlotChip

Step = Literal["collect", "price", "slot", "sent"]

# At most this many time chips under one reply (UX-DR8). More times -> an "Other times" chip.
SLOT_CHIPS = 4


# A Booking in these states means the team owns the job now, or has done it: the chat is at "sent".
# "completed" too (Story 9.3): "Thanks!" after a done job must not show a new Price for it.
# An expired, declined or cancelled one does not: the Customer may pick a time again.
_SENT_STATES: frozenset[BookingState] = frozenset({"requested", "confirmed", "completed"})

# A Booking in these states is CLOSED: that job is settled, so the Customer may start another one
# in this chat (issue #125). An open request ("requested") is not: the team decides it first.
_NEW_ROUND_STATES: frozenset[BookingState] = frozenset({"confirmed", "completed", "declined", "expired", "cancelled"})

# Where the job stands, in words for the prompt (Story 9.3). Only while a Booking is confirmed does
# its progress count. A closed one with no job (declined, expired, cancelled) is "none".
_BOOKING_WORDS: dict[BookingState, str] = {
    "requested": "waiting for the team to confirm",
    "confirmed": "confirmed by the team",
    "completed": "finished",
}
_PROGRESS_WORDS: dict[JobProgress, str] = {
    "on_the_way": "confirmed, and the technician is on the way",
    "started": "confirmed, and the technician started the job",
}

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
class SlotTime:
    """One free time the Agent may offer: when it starts, and its label for the chip (Story 6.6)."""

    starts_at: datetime
    label: str


@dataclass(frozen=True)
class BookingFlow:
    """Where one booking chat stands. Frozen: a change makes a new flow (after_save).

    missing: the booking details still to collect, names only, in inbox's order.
    services: the Business's active Services (for the Service chips and the prompt).
    quote: the open Price quote for the chosen Service, or None (Story 6.5). It feeds the step
      and the Price chip only, never the prompt: the model never sees the Price (AR-13).
    booking_state: the effective state of the chat's newest Booking, or None (Story 6.6).
    progress: how far that Booking's job is (Story 9.3).
    slot_times: the free times to offer at the slot step, soonest first (Story 6.6)."""

    missing: tuple[str, ...]
    services: tuple[ServiceFact, ...]
    quote: QuoteOut | None = None
    booking_state: BookingState | None = None
    progress: JobProgress = "not_started"
    slot_times: tuple[SlotTime, ...] = ()

    @property
    def step(self) -> Step:
        # An open, confirmed or done Request comes FIRST: the team owns the job now, whatever else.
        if self.booking_state in _SENT_STATES:
            return "sent"
        # Then missing details: a Service turned off after an accept is missing again.
        if self.missing:
            return "collect"
        if self.quote is None or not self.quote.accepted:
            return "price"
        return "slot"

    @property
    def allowed_tools(self) -> frozenset[str]:
        """The tool names the AI may ask for now: the step's tools, plus start_new_booking when
        the newest Booking is closed (at any step: a declined chat is back at price or slot)."""
        if self.booking_state in _NEW_ROUND_STATES:
            return ALLOWED_TOOLS[self.step] | {"start_new_booking"}
        return ALLOWED_TOOLS[self.step]

    def chips(self) -> list[ChatAction]:
        """The chips (tap buttons) under the reply. Built by code, never by the AI (UX-DR9).

        - collect, Service still missing: one chip per Service. No Services -> no chips.
        - price, with a quote: "Accept ₹X" (carries the quote id) and "No" (UX-DR8). A tap sends
          only which chip; inbox copies this chip back from the saved reply (AR-13).
        - slot: the first SLOT_CHIPS free times, plus "Other times" when there are more.
          No free time at all -> only "Talk to the team" (Story 6.6).
        - anything else (sent included): no chips."""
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
        if self.step == "slot":
            if not self.slot_times:
                return [ActionChip(type="action", action="talk_to_team", label="Talk to the team")]
            chips: list[ChatAction] = [
                SlotChip(type="slot", starts_at=t.starts_at, label=t.label) for t in self.slot_times[:SLOT_CHIPS]
            ]
            if len(self.slot_times) > SLOT_CHIPS:
                chips.append(ActionChip(type="action", action="other_times", label="Other times"))
            return chips
        return []

    def after_save(self, missing: list[str] | None) -> BookingFlow:
        """The flow after a save. missing: the save's REAL missing list; None = nothing was saved,
        so nothing changes (story 6.11: the reply must match what really happened).
        A save also drops the quote: it may have changed the Service, and a quote belongs to one
        Service. The turn then reads the quote again for the Service chosen now (settle.settle_tap)."""
        return self if missing is None else replace(self, missing=tuple(missing), quote=None)

    def new_round(self, missing: list[str]) -> BookingFlow:
        """The flow after start_new_booking (issue #125). missing: the details still missing now
        (the job's problem and Service). The old Booking, quote, and times belong to the old job."""
        return replace(self, missing=tuple(missing), quote=None, slot_times=()).with_booking(None)

    def with_quote(self, quote: QuoteOut | None) -> BookingFlow:
        """The flow after code made or accepted a quote (Story 6.5)."""
        return replace(self, quote=quote)

    def with_slots(self, slot_times: tuple[SlotTime, ...]) -> BookingFlow:
        """The flow with the free times to offer at the slot step (Story 6.6)."""
        return replace(self, slot_times=slot_times)

    def with_booking(self, state: BookingState | None) -> BookingFlow:
        """The flow after code made a Booking Request (Story 6.6). Its job has not started."""
        return replace(self, booking_state=state, progress="not_started")

    def prompt_blanks(self) -> dict[str, str]:
        """The flow's blanks in the reply prompt (context.system_prompt adds the Business facts).
        Service ids and names only: never a Price (AD-8), never a Slot time (the chips show them)."""
        services = "\n".join(f"- {s.service_id}: {s.name}" for s in self.services)
        return {
            "step": self.step,
            "missing_details": ", ".join(self.missing) or "none",
            "services": ("\n" + services) if services else "none (do not ask which Service)",
            # Only at slot are the times on screen: at price and sent there are no time buttons.
            "free_times": "shown as buttons" if self.step == "slot" and self.slot_times else "none",
            # May the AI start a booking for another job (issue #125)? "not yet": a Request is open.
            "new_booking": self._new_booking_word(),
            # How far THIS job is (Story 9.3). From the Booking, never from a line in the chat: that
            # line may be about another job.
            "booking": self._booking_words(),
        }

    def _booking_words(self) -> str:
        if self.booking_state is None:
            return "none"
        if self.booking_state == "confirmed" and self.progress in _PROGRESS_WORDS:
            return _PROGRESS_WORDS[self.progress]
        return _BOOKING_WORDS.get(self.booking_state, "none")

    def _new_booking_word(self) -> str:
        if "start_new_booking" in self.allowed_tools:
            return "allowed"
        return "not yet" if self.booking_state == "requested" else "not needed"


def slot_label(starts_at: datetime, tz: ZoneInfo, today: date) -> str:
    """A short time label for a Slot chip, in the Business's time zone (Story 6.6):
    "Today 4:30 pm", "Tomorrow 10:00 am", or "Thu 10 Dec, 12:00 pm".

    today: the Business's date now (passed in, so this stays pure and easy to test)."""
    local = starts_at.astimezone(tz)
    clock = clock_text(local)
    if local.date() == today:
        return f"Today {clock}"
    if local.date() == today + timedelta(days=1):
        return f"Tomorrow {clock}"
    return f"{WEEKDAYS[local.weekday()]} {local.day} {MONTHS[local.month - 1]}, {clock}"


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
