# Tests for evals/engine/businesses.py: the eval-only Businesses (Story 7.3).
from app.modules.demo.data import SEED_BUSINESSES
from evals.engine.businesses import EVAL_BUSINESSES


def test_evals_add_full_to_the_demo_businesses():
    assert set(EVAL_BUSINESSES) == {"solo", "team", "full"}
    assert {key: EVAL_BUSINESSES[key] for key in SEED_BUSINESSES} == SEED_BUSINESSES
    assert "full" not in SEED_BUSINESSES


def test_full_business_never_has_a_free_time():
    # Behaviour: open 20 minutes a day, and every Service is longer, so no Slot fits.
    full = EVAL_BUSINESSES["full"]
    assert (full.opens, full.closes) == ("09:00", "09:20")
    assert full.open_days  # open days, so it still takes requests (business.service taking_requests)
    assert all(service.duration_minutes > 20 for service in full.services)


def test_full_business_is_fake():
    full = EVAL_BUSINESSES["full"]
    assert full.owner_email.endswith("@example.com")
    assert all(service.price_paise > 0 for service in full.services)
