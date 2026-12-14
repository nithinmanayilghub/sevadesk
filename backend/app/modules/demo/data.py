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

    key: Literal["solo", "team", "full"]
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

# For the no_free_slot evals (Story 7.3). It is open every working day, but only for 20 minutes,
# and every Service takes longer. So it still takes requests (it has Services and Working Hours),
# but no time ever fits: the Agent can never offer a Slot. A Business with NO open days would not
# work: it is "not taking requests" (business.service), so no real Customer could reach it.
# The Epic 8 demo seed must pick "solo" and "team" by key, not this one.
FULL = SeedBusiness(
    key="full",
    name="BrightSpark Electricals",
    owner_email="owner.full@example.com",
    technician_emails=(),
    services=(
        SeedService("Switch repair", 30, 14900),
        SeedService("Light fitting", 45, 29900),
    ),
    open_days=MONDAY_TO_SATURDAY,
    opens="09:00",
    closes="09:20",
)

SEED_BUSINESSES: dict[str, SeedBusiness] = {"solo": SOLO, "team": TEAM, "full": FULL}
