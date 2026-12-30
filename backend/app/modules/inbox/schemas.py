# Request and response shapes of the public chat routes (story 4.1). The backend owns every
# body rule; the Chat Page shows the message it gets back.
#
# No conversation_id in or out, on purpose (AR-10): a visitor is known only by their cookie,
# so there is no id to guess or swap.
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_core import PydanticCustomError

from app.modules.bookings.schemas import (
    BookingBadge,
    BookingChoice,
    BookingRequestOut,
    ChatBooking,
    JobStep,
    RequestChange,
)

MAX_BODY = 2000  # characters

# Line breaks and tabs are normal in a chat. Every other control character (Cc) is refused.
# So is a lone surrogate (Cs): half of an emoji's code with no other half. JSON allows it,
# but it is not real text, and Postgres cannot store it (a 500 without this check).
_ALLOWED_CONTROL = {"\n", "\r", "\t"}
_REFUSED_CATEGORIES = {"Cc", "Cs"}


def _has_refused_characters(value: str, allowed: set[str]) -> bool:
    """True when the text has a control character (Cc) or a lone surrogate (Cs) not in `allowed`."""
    return any(unicodedata.category(char) in _REFUSED_CATEGORIES and char not in allowed for char in value)


def detect_lang(body: str) -> Literal["en", "hi"]:
    """ "hi" when the text has Devanagari letters (U+0900–U+097F), else "en".

    Used for lang="hi" on the Chat Page (UX-DR32), so screen readers and fonts treat the
    text as Hindi. Hindi written in Latin letters (Hinglish) stays "en" for now; the Agent
    stories detect the language properly.
    """
    return "hi" if any("ऀ" <= char <= "ॿ" for char in body) else "en"


class SendMessageIn(BaseModel):
    body: str
    # Made by the browser for each new Message, and sent again on a retry. The server saves
    # one Message per id (idempotent send, AD-8), so a retry never makes a copy.
    client_message_id: uuid.UUID

    @field_validator("body")
    @classmethod
    def clean_body(cls, value: str) -> str:
        # Checked BEFORE strip: a hidden character at the end must not slip through.
        # Postgres cannot store NUL (\x00): without this check it would be a 500, not a 422.
        if _has_refused_characters(value, allowed=_ALLOWED_CONTROL):
            raise PydanticCustomError("message_bad_characters", "This message has characters we cannot save.")
        value = value.strip()
        if not value:
            raise PydanticCustomError("message_empty", "Write a message first.")
        if len(value) > MAX_BODY:
            raise PydanticCustomError("message_too_long", "A message can be at most 2000 characters.")
        return value


class ServiceChip(BaseModel):
    """A button under an Agent reply (story 6.4, UX-DR9). Tap = send its label as a Message."""

    type: Literal["service"]
    service_id: uuid.UUID
    label: str


class PriceChip(BaseModel):
    """ "Accept ₹X" under the Agent reply that shows a Price (Story 6.5, UX-DR8).

    Code builds it from a bookings quote; the model never sees it (AR-13). A tap sends only
    WHICH chip (ChipRef), and inbox copies this chip, quote_id included, from its own row.
    """

    type: Literal["price"]
    quote_id: uuid.UUID
    label: str


class SlotChip(BaseModel):
    """One free time under the Agent reply (Story 6.6). Tap = ask for a Booking at starts_at.

    Code builds it from the free Slots; the model never sees the times (AR-13). Like PriceChip,
    a tap sends only WHICH chip, and inbox copies starts_at from its own saved reply.
    """

    type: Literal["slot"]
    starts_at: datetime
    label: str  # "Tomorrow 10:00 am", in the Business's time zone


class ActionChip(BaseModel):
    """A plain choice under an Agent reply: "No" (Story 6.5), "Other times" and "Talk to the team"
    (Story 6.6). Only these actions: the server never makes any other, so it never reads one back."""

    type: Literal["action"]
    action: Literal["no", "other_times", "talk_to_team"]
    label: str


# One chip: a union picked by its "type" field (a discriminated union). Pydantic reads "type"
# first and then checks only that one class, so the error for a bad chip is short and clear.
ChatAction = Annotated[ServiceChip | PriceChip | SlotChip | ActionChip, Field(discriminator="type")]


class ChipRef(BaseModel):
    """Which chip the Customer tapped: the Agent Message (seq) and its place in the row (index).

    Only these two numbers come from the browser. inbox copies the real chip from its own saved
    Message, so a forged quote_id or Price can never get in (AR-13). No upper bound on index:
    _tapped_chip checks the range, and any index past the chips is plain text, not an error.
    """

    seq: int = Field(ge=1)
    index: int = Field(ge=0)


class ChatSendIn(SendMessageIn):
    """A Customer send on the Chat Page. chip is set when the Message came from a chip tap.

    The team reply keeps SendMessageIn: a team member never taps an Agent chip.
    """

    chip: ChipRef | None = None


class MessageOut(BaseModel):
    """One Message as the Chat Page sees it. No ids except the browser's own client_message_id."""

    seq: int  # 1, 2, 3, … the order inside the Conversation
    author_type: str  # customer | agent | user | system
    body: str
    lang: str  # en | hi
    client_message_id: uuid.UUID | None
    # Chips under an Agent reply (story 6.4). On a Customer Message: the chip they tapped,
    # copied by the server (Story 6.5). [] otherwise.
    actions: list[ChatAction]
    created_at: datetime
    # Story 9.3, for the Agent's code only. exclude: never in an HTTP answer or the API schema.
    is_notice: bool = Field(default=False, exclude=True)


class ChatSnapshot(BaseModel):
    """The Conversation's state now: who has it, whether a reply is owed (6.1), its Booking (6.6, AD-7)."""

    conversation_state: str  # agent | handoff | closed
    # True while the Agent still owes the Customer a reply (story 6.1). Derived on every poll,
    # never stored: see inbox.conversation.reply_pending. The Chat Page then polls faster and shows "…".
    reply_pending: bool
    # The chat's newest Booking, or None (Stories 6.6, 6.9): its effective state and, while the
    # request is open, when it expires. ONE value, so the pair always travels together. Derived on
    # read (bookings.chat_booking), like reply_pending. The Chat Page flips "requested" to
    # "expired" by itself at expires_at, because a "no change" poll never reads Postgres.
    booking: ChatBooking | None


class ChatPollOut(BaseModel):
    """One poll answer (story 4.2). The same shape for the first load and every later poll."""

    changed: bool  # False: nothing new since the cursor; keep what is on screen
    messages: list[MessageOut]  # only the ones after the cursor, oldest first; [] when not changed
    snapshot: ChatSnapshot | None  # None when not changed, or before the first Message
    cursor: str | None  # send it back on the next poll; None before the first Message


# v1.<business_id>.<after_seq>.<version>. fullmatch, not match + $: "$" also accepts a trailing "\n".
_CURSOR_SHAPE = re.compile(r"v1\.([0-9a-f-]{36})\.(\d{1,9})\.(\d{1,15})")


@dataclass(frozen=True)
class ChatCursor:
    """Where a Chat Page is: which Business, the last seq it has, and the version it saw.

    "Opaque" for the browser: it keeps the text and sends it back, and never reads inside.
    Nothing in it is secret or trusted: the server checks it against the cookie (story 4.2).
    No conversation_id inside, on purpose (AR-10).
    """

    business_id: uuid.UUID
    after_seq: int
    version: int

    def format(self) -> str:
        return f"v1.{self.business_id}.{self.after_seq}.{self.version}"

    @classmethod
    def parse(cls, raw: str | None) -> ChatCursor | None:
        """The cursor, or None for anything we did not make (then the poll sends everything)."""
        match = _CURSOR_SHAPE.fullmatch(raw) if raw else None
        if match is None:
            return None
        try:
            business_id = uuid.UUID(match[1])  # 36 dashes fit the shape but are not a UUID
        except ValueError:
            return None
        return cls(business_id=business_id, after_seq=int(match[2]), version=int(match[3]))


# ---------------------------------------------------------------- the Inbox list (story 4.3, FR-23)

PREVIEW_CHARS = 120


def preview(body: str) -> str:
    """A Message as one short line: line breaks and runs of spaces become one space, then cut.

    The cut counts code points, so it never splits one character; it can split a Devanagari
    cluster (क्ष) at the very end, which the screen hides anyway (CSS truncate).
    """
    return " ".join(body.split())[:PREVIEW_CHARS]


class InboxRow(BaseModel):
    """One Conversation in the Inbox list. No name or phone yet: no story has collected them."""

    conversation_id: uuid.UUID
    state: Literal["agent", "handoff", "closed"]  # the badge: Agent / Needs Human / Closed
    last_message_preview: str  # one line, at most PREVIEW_CHARS
    last_message_at: datetime  # sorts the list; shown in the Business timezone
    # The Booking pill (Stories 6.8, 6.9; AD-10: derived on read, never stored): "requested" =
    # an open Booking Request; "expired" = its newest Booking expired (follow up); None = neither.
    booking_badge: BookingBadge | None


class InboxPage(BaseModel):
    """One page of the Inbox, Needs Human first, then newest activity first."""

    conversations: list[InboxRow]
    next_cursor: str | None  # send it back for the next page; None on the last page
    chat_slug: str  # the empty Inbox's "Copy link" (Staff cannot read /setup)
    timezone: str  # the Business timezone, e.g. "Asia/Kolkata": times show in it (UX-DR4)


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_ONE_MICROSECOND = timedelta(microseconds=1)
# v1.<pinned 0|1>.<microseconds since 1970 UTC>.<conversation_id>. fullmatch, like ChatCursor.
_INBOX_CURSOR_SHAPE = re.compile(r"v1\.([01])\.(\d{1,17})\.([0-9a-f-]{36})")


@dataclass(frozen=True)
class InboxCursor:
    """A keyset cursor: the sort key of the last row on a page. The next page starts after it.

    Why not "skip the first 20 rows" (OFFSET)? A new Message moves a chat to the top, so
    every row shifts by one, and OFFSET would show one row twice. A sort key does not shift.
    The time is whole microseconds (an integer), so it round-trips exactly (no float).
    Nothing in it is secret: it only says where to start, inside the User's own Business.
    """

    pinned: bool  # the row was Needs Human
    last_message_at: datetime
    conversation_id: uuid.UUID  # the tie-breaker when two rows have the same time

    def format(self) -> str:
        micros = (self.last_message_at - _EPOCH) // _ONE_MICROSECOND
        return f"v1.{int(self.pinned)}.{micros}.{self.conversation_id}"

    @classmethod
    def parse(cls, raw: str) -> InboxCursor | None:
        """The cursor, or None for anything we did not make."""
        match = _INBOX_CURSOR_SHAPE.fullmatch(raw)
        if match is None:
            return None
        try:
            conversation_id = uuid.UUID(match[3])  # 36 dashes fit the shape but are not a UUID
        except ValueError:
            return None
        return cls(
            pinned=match[1] == "1",
            last_message_at=_EPOCH + int(match[2]) * _ONE_MICROSECOND,
            conversation_id=conversation_id,
        )


class ConversationStateOut(BaseModel):
    """Who replies now, after Take over or Give back (story 4.4): agent | handoff | closed."""

    state: Literal["agent", "handoff", "closed"]


class CustomerOut(BaseModel):
    """The Customer detail sheet (story 4.5). No name or phone yet: those come in a later story."""

    customer_id: uuid.UUID
    created_at: datetime  # "Customer since"
    conversation_count: int
    message_count: int
    booking_count: int  # every state: the delete removes them all (story 5.5)


class NeedsHumanCount(BaseModel):
    """How many Conversations wait for a human: the red number on the Inbox tab (UX-DR16)."""

    count: int


# ---------------------------------------------------------------- Bookings made by the team (story 5.2)

MAX_NAME = 100  # characters
# Spaces, dashes and brackets people type between digits. They carry no meaning.
_PHONE_SEPARATORS = re.compile(r"[\s\-()]")
# A valid Indian mobile number (PRD FR-16): 10 digits that start with 6-9, with an optional
# +91, 91 or 0 in front. [0-9], not \d: \d also matches Devanagari and other digits, and then
# one phone could be stored in two ways, which breaks the "one Customer per phone" rule.
_INDIAN_MOBILE = re.compile(r"(?:\+91|91|0)?([6-9][0-9]{9})")


# Hindi (Devanagari) digits ० to ९ -> 0 to 9 (story 6.4). A Customer chatting in Hindi may type
# their phone that way. We change them to Latin digits FIRST, so the number has one stored form.
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def normalize_phone(raw: str) -> str:
    """One stored form for every way of writing one number: "+91" + 10 digits."""
    match = _INDIAN_MOBILE.fullmatch(_PHONE_SEPARATORS.sub("", raw.translate(_DEVANAGARI_DIGITS)))
    if match is None:
        # PydanticCustomError, not ValueError: Pydantic would put "Value error, " in front.
        raise PydanticCustomError("phone_invalid", "Enter a valid Indian mobile number.")
    return "+91" + match.group(1)


def clean_name(value: str) -> str:
    """A Customer's name, trimmed. One rule for the team's phone-ins and the Agent (story 6.4)."""
    # A name is one line: no control character at all, not even a line break.
    if _has_refused_characters(value, allowed=set()):
        raise PydanticCustomError("name_bad_characters", "This name has characters we cannot save.")
    value = value.strip()
    if not value:
        raise PydanticCustomError("name_empty", "Enter the customer's name.")
    if len(value) > MAX_NAME:
        raise PydanticCustomError("name_too_long", "A name can be at most 100 characters.")
    return value


class ConversationBookingIn(BookingChoice):
    """A Booking made by hand from a Conversation in any state (UJ-2). The Customer is the chat's.

    The fields and their rules (Service, time, Technician) come from bookings' BookingChoice.
    """


class PhoneBookingIn(ConversationBookingIn):
    """A Booking for a Customer who phoned (FR-27). Personal data: never logged (AD-13)."""

    customer_name: str
    customer_phone: str

    @field_validator("customer_name")
    @classmethod
    def clean_customer_name(cls, value: str) -> str:
        return clean_name(value)

    @field_validator("customer_phone")
    @classmethod
    def clean_phone(cls, value: str) -> str:
        return normalize_phone(value)


# ---------------------------------------------------------------- booking details from the Agent (story 6.4)
# What the Agent must collect before a booking (FR-16). ONE name per field, used in the tool's
# arguments AND in saved / errors / missing, so the model never has to translate.
DETAIL_FIELDS = ("name", "phone", "address", "problem", "service_id")
MAX_DETAIL = 500  # characters: an address or a problem description


class BookingDetailsIn(BaseModel):
    """The details the Agent's save tool got from the model. All raw text: the service checks
    each field alone, so one bad field never blocks the good ones. Personal data (AD-13)."""

    # extra="forbid": a key the tool does not define is refused ("bad arguments"), never ignored.
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    phone: str | None = None
    address: str | None = None
    problem: str | None = None
    service_id: str | None = None


class BookingDetailsStatus(BaseModel):
    """What one save did, for the model to read: never the values themselves (AD-13).

    errors: field -> what the Agent should do (e.g. ask again). When a person has the chat, the
    save raises ChatTaken instead: there is no status to read."""

    saved: list[str]
    errors: dict[str, str]
    missing: list[str]


def clean_detail(value: str) -> str:
    """An address or a problem description, trimmed. Line breaks are fine; other control
    characters and very long text are refused (ValueError)."""
    if _has_refused_characters(value, allowed=_ALLOWED_CONTROL):
        raise ValueError("bad characters")
    value = value.strip()
    if len(value) > MAX_DETAIL:
        raise ValueError("too long")
    return value


# ---------------------------------------------------------------- Staff act on a Booking Request (story 6.8)
MAX_DECLINE_REASON = 200  # characters: one short sentence for the Customer


class RequestConfirmIn(BaseModel):
    """Confirm at the request's own Slot. None = "the only Technician" (UX-DR29)."""

    technician_membership_id: uuid.UUID | None = None


class RequestChangeIn(RequestChange):
    """A new Slot (and maybe a Technician), then confirm. The rules live in bookings' RequestChange."""


class RequestDeclineIn(BaseModel):
    """Why the Business cannot take the job. The Customer sees it word for word (UX-DR21)."""

    reason: str

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, value: str) -> str:
        # One line: no control character at all, like a name.
        if _has_refused_characters(value, allowed=set()):
            raise PydanticCustomError("reason_bad_characters", "Remove the special characters.")
        value = value.strip()
        if not value:
            raise PydanticCustomError("reason_empty", "Pick or type a reason.")
        if len(value) > MAX_DECLINE_REASON:
            raise PydanticCustomError("reason_too_long", "Keep the reason to 200 characters or fewer.")
        return value


class BookingRequestCard(BookingRequestOut):
    """The Booking Request card in a Conversation (Story 6.8, UX-DR10): bookings' facts plus the
    Customer facts inbox owns. Personal data: never logged (AD-13)."""

    customer_name: str | None  # the name saved in this chat, else the Customer's stored name
    customer_phone: str | None
    problem: str | None  # what the Customer said is wrong (Story 6.4)


# The System Message markers of a Staff decision (story 6.8). inbox.service writes them; the Agent
# reads them (agent/context.py) to show the AI a neutral line instead (the AI never sees a Slot time).
CONFIRMED_PREFIX = "Confirmed: "
DECLINED_MARKER = " can't take this request. Reason: "

# How the line about each job step starts (Story 9.3, FR-34): "On the way: AC service.".
PROGRESS_PREFIXES: dict[JobStep, str] = {
    "on_the_way": "On the way: ",
    "started": "Started: ",
    "done": "Done: ",
}


class JobStepIn(BaseModel):
    """One tap on the Jobs page (Story 9.2)."""

    step: JobStep
