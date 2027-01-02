# The fake demo Businesses (Story 7.1): fake data only, a solo and a team Business.
from app.modules.demo.data import SEED_BUSINESSES


def test_only_fake_emails():
    # example.com is reserved for examples, so no real person can own these addresses (FR-30).
    for spec in SEED_BUSINESSES.values():
        for email in (spec.owner_email, *spec.technician_emails):
            assert email.endswith("@example.com")


def test_business_shapes():
    # Behaviour (Story 7.3 review): the demo list holds only real-looking Businesses; the fully
    # booked eval Business lives in evals/engine/businesses.py, so no demo seed can pick it up.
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


def test_demo_chats_are_fake_and_valid():
    # Story 8.2: the demo chats use only fake people, and only Services their Business sells.
    from app.modules.demo.data import DEMO_CHATS, DEMO_PHONE_INS
    from app.modules.inbox.schemas import normalize_phone

    assert set(DEMO_CHATS) == set(SEED_BUSINESSES)
    for key, chats in DEMO_CHATS.items():
        assert {chat.outcome for chat in chats} == {"open", "handoff", "booked", "requested"}
        for chat in chats:
            assert SEED_BUSINESSES[key].service(chat.service) is not None
        requested = [chat for chat in chats if chat.outcome == "requested"]
        assert all(chat.customer_name and chat.customer_phone and chat.address for chat in requested)
        phone_ins = DEMO_PHONE_INS[key]
        assert all(SEED_BUSINESSES[key].service(p.service) is not None for p in phone_ins)
        names = [chat.customer_name for chat in requested] + [p.name for p in phone_ins]
        phones = [chat.customer_phone for chat in requested] + [p.phone for p in phone_ins]
        assert all(name.startswith("Demo") for name in names)
        assert all(normalize_phone(phone) for phone in phones)
        # A shared phone would merge two Customers into one and change the demo's counts.
        assert len(set(phones)) == len(phones)
