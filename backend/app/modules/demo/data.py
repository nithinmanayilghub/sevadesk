# The two fake Businesses that evals use (Story 7.1, FR-30). Fake data only: no real person,
# phone or address. Evals and the Epic 8 demo seed both read this file, so the data lives in
# ONE place. seed.py turns one of these into real rows.
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class SeedService:
    name: str
    duration_minutes: int
    price_paise: int  # 49900 = Rs 499


@dataclass(frozen=True)
class SeedBusiness:
    """One fake Business: its Owner, its Technicians, its Services, and its Working Hours."""

    key: Literal["solo", "team", "full"]  # "full" is eval-only: evals/engine/businesses.py
    name: str
    owner_email: str
    technician_emails: tuple[str, ...]  # invited Technicians; the Owner is a Technician too
    services: tuple[SeedService, ...]
    open_days: tuple[str, ...]  # WeekIn field names, e.g. "monday"; the other days are closed
    # "HH:MM" text, because the Working Hours form (DayIn) accepts only text.
    opens: str
    closes: str

    def service(self, name: str) -> SeedService | None:
        """The Service with this exact name, or None when this Business does not offer it."""
        return next((service for service in self.services if service.name == name), None)


MONDAY_TO_SATURDAY = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday")

SOLO = SeedBusiness(
    key="solo",
    name="CoolBreeze AC Care",
    owner_email="owner.solo@example.com",
    technician_emails=(),
    services=(
        SeedService("AC service", 60, 49900),
        SeedService("AC gas refill", 90, 249900),
    ),
    open_days=MONDAY_TO_SATURDAY,
    opens="09:00",
    closes="18:00",
)

TEAM = SeedBusiness(
    key="team",
    name="HomeFix Services",
    owner_email="owner.team@example.com",
    technician_emails=("tech1.team@example.com", "tech2.team@example.com"),
    services=(
        SeedService("Tap repair", 30, 19900),
        SeedService("Fan installation", 45, 34900),
        SeedService("Bathroom deep cleaning", 120, 149900),
    ),
    open_days=MONDAY_TO_SATURDAY,
    opens="09:00",
    closes="18:00",
)


SEED_BUSINESSES: dict[str, SeedBusiness] = {"solo": SOLO, "team": TEAM}


# ---------------------------------------------------------------- demo activity (Story 8.2)
# The chats and Bookings the demo starts with, so the Dashboard, Inbox and Calendar are not
# empty. Evals never read these. Fake people only: names start with "Demo", and the phones are
# a made-up set (90000000NN). Every phone in one Business is different: a shared phone would
# merge two Customers into one.


@dataclass(frozen=True)
class SeedChat:
    """One demo chat: the Customer's first Message, the Agent's answer, and how it ends."""

    customer_says: str
    agent_says: str
    # open: the Agent still chats. handoff: a person took over. booked: the team made a
    # confirmed Booking from the chat. requested: a waiting Booking Request (amber card).
    outcome: Literal["open", "handoff", "booked", "requested"]
    service: str  # the name of a Service this Business sells
    # Only a "requested" chat needs these: the Agent collects them before the request.
    customer_name: str | None = None
    customer_phone: str | None = None
    address: str | None = None


DEMO_CHATS: dict[str, tuple[SeedChat, ...]] = {
    "solo": (
        SeedChat(
            "Hi, how much is an AC service?", "An AC service is Rs 499 and takes about 1 hour.", "open", "AC service"
        ),
        SeedChat(
            "My AC is leaking water. Can someone call me?",
            "I will ask the team to reply to you here.",
            "handoff",
            "AC service",
        ),
        SeedChat("I need a gas refill this week.", "Sure. The team will confirm a time.", "booked", "AC gas refill"),
        SeedChat(
            "Please book an AC service.",
            "Thanks. I sent your request to the team.",
            "requested",
            "AC service",
            customer_name="Demo Asha",
            customer_phone="9000000001",
            address="12 Demo Street, Kochi",
        ),
    ),
    "team": (
        SeedChat(
            "Do you install ceiling fans?",
            "Yes. Fan installation is Rs 349 and takes 45 minutes.",
            "open",
            "Fan installation",
        ),
        SeedChat(
            "Water is everywhere in my bathroom!", "I will ask the team to reply to you here.", "handoff", "Tap repair"
        ),
        SeedChat(
            "Can you deep clean my bathroom?", "Sure. The team will confirm a time.", "booked", "Bathroom deep cleaning"
        ),
        SeedChat(
            "My kitchen tap drips. Please fix it.",
            "Thanks. I sent your request to the team.",
            "requested",
            "Tap repair",
            customer_name="Demo Ravi",
            customer_phone="9000000011",
            address="7 Demo Road, Kochi",
        ),
    ),
}


@dataclass(frozen=True)
class SeedPhoneIn:
    """A Customer who phoned in. The team booked them: their Booking is confirmed."""

    name: str
    phone: str
    service: str  # the name of a Service this Business sells


DEMO_PHONE_INS: dict[str, tuple[SeedPhoneIn, ...]] = {
    "solo": (SeedPhoneIn(name="Demo Meera", phone="9000000002", service="AC service"),),
    "team": (SeedPhoneIn(name="Demo Joseph", phone="9000000012", service="Tap repair"),),
}
