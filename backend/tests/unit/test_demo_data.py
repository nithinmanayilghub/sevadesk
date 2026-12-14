# The fake eval Businesses (Story 7.1): fake data only, a solo, a team, and a fully booked Business.
from app.modules.demo.data import SEED_BUSINESSES


def test_only_fake_emails():
    # example.com is reserved for examples, so no real person can own these addresses (FR-30).
    for spec in SEED_BUSINESSES.values():
        for email in (spec.owner_email, *spec.technician_emails):
            assert email.endswith("@example.com")


def test_business_shapes():
    assert SEED_BUSINESSES["solo"].technician_emails == ()
    assert len(SEED_BUSINESSES["team"].technician_emails) == 2


def test_full_business_never_has_a_free_time():
    # Behaviour (Story 7.3): open 20 minutes a day, and every Service is longer, so no Slot fits.
    full = SEED_BUSINESSES["full"]
    assert (full.opens, full.closes) == ("09:00", "09:20")
    assert full.open_days  # open days, so it still takes requests (business.service taking_requests)
    assert all(service.duration_minutes > 20 for service in full.services)


def test_service_names_unique_and_priced():
    for spec in SEED_BUSINESSES.values():
        names = [service.name for service in spec.services]
        assert len(names) == len(set(names))
        assert all(service.price_paise > 0 for service in spec.services)


def test_service_lookup():
    assert SEED_BUSINESSES["solo"].service("AC service").price_paise == 49900
    assert SEED_BUSINESSES["solo"].service("Tap repair") is None
