# The Businesses the evals seed (Story 7.3): the two demo Businesses, plus one fully booked
# Business that only evals need. It lives here, not in app/modules/demo/data.py, so a demo seed
# can never pick it up by looping over SEED_BUSINESSES.
from app.modules.demo.data import MONDAY_TO_SATURDAY, SEED_BUSINESSES, SeedBusiness, SeedService

# For the no_free_slot evals. It is open every working day, but only for 20 minutes, and every
# Service takes longer. So it still takes requests (it has Services and Working Hours), but no time
# ever fits: the Agent can never offer a Slot. A Business with NO open days would not work: it is
# "not taking requests" (business.service), so no real Customer could reach it.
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

EVAL_BUSINESSES: dict[str, SeedBusiness] = {**SEED_BUSINESSES, "full": FULL}
