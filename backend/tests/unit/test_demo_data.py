# The fake demo Businesses (Story 7.1): fake data only, a solo and a team Business.
from app.modules.demo.data import SEED_BUSINESSES


def test_only_fake_emails():
    # example.com is reserved for examples, so no real person can own these addresses (FR-30).
    for spec in SEED_BUSINESSES.values():
        for email in (spec.owner_email, *spec.technician_emails):
            assert email.endswith("@example.com")


def test_business_shapes():
    # Behaviour (Story 7.3 review): the demo list holds only real-looking Businesses; the fully
    # booked eval Business lives in evals/eval_businesses.py, so no demo seed can pick it up.
    assert set(SEED_BUSINESSES) == {"solo", "team"}
    assert SEED_BUSINESSES["solo"].technician_emails == ()
    assert len(SEED_BUSINESSES["team"].technician_emails) == 2


def test_service_names_unique_and_priced():
    for spec in SEED_BUSINESSES.values():
        names = [service.name for service in spec.services]
        assert len(names) == len(set(names))
        assert all(service.price_paise > 0 for service in spec.services)


def test_service_lookup():
    assert SEED_BUSINESSES["solo"].service("AC service").price_paise == 49900
    assert SEED_BUSINESSES["solo"].service("Tap repair") is None
