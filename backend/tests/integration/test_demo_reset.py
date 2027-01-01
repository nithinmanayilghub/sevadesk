# Story 8.2: the demo reset. It must put the demo back to its seeded state, and it must NEVER
# touch a real Business. No test commits: closing the session rolls everything back.
import logging
from dataclasses import replace
from datetime import UTC, datetime

from sqlalchemy.orm import Session
from tests.integration.conftest import GOOD_PASSWORD, tenant_row_counts

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.accounts import team
from app.modules.accounts.schemas import InviteRequest, Role
from app.modules.assistant.models import SavedAnswer
from app.modules.business import service as business_service
from app.modules.business.schemas import ServiceIn
from app.modules.demo.chats import seed_activity
from app.modules.demo.data import SEED_BUSINESSES
from app.modules.demo.reset import reset_demo
from app.modules.demo.seed import seed_business


def _all_counts(session, made) -> dict[str, dict[str, int]]:
    return {key: tenant_row_counts(session, seeded.business_id) for key, seeded in made.items()}


def test_reset_on_empty_database_seeds(migrated_db):
    with Session(get_engine()) as session:
        made = reset_demo(session)
        assert set(made) == {"solo", "team"}
        assert all(counts["conversations"] == 4 for counts in _all_counts(session, made).values())


def test_reset_returns_demo_to_seeded_state(migrated_db):
    with Session(get_engine()) as session:
        first = reset_demo(session)
        first_counts = _all_counts(session, first)
        # A visitor changes the demo: a new Service.
        with tenant_scope(first["solo"].business_id):
            business_service.create_service(
                session,
                first["solo"].owner,
                ServiceIn(name="Visitor test", duration_minutes=30, price_paise=100, is_active=True),
            )

        second = reset_demo(session)
        session.flush()

        assert _all_counts(session, second) == first_counts
        assert second["solo"].business_id != first["solo"].business_id
        assert all(count == 0 for count in tenant_row_counts(session, first["solo"].business_id).values())
        with tenant_scope(second["solo"].business_id):
            names = {service.name for service in business_service.list_active_services(session)}
        assert names == {service.name for service in SEED_BUSINESSES["solo"].services}


def test_reset_deletes_saved_answers(migrated_db):
    # A saved answer points at the Owner's membership, so the reset must delete it first.
    with Session(get_engine()) as session:
        solo = reset_demo(session)["solo"]
        session.add(
            SavedAnswer(
                business_id=solo.business_id,
                membership_id=solo.owner.membership_id,
                asked_at=datetime.now(UTC),
                question="How many jobs?",
                request={"topic": "completed_jobs"},
                result={},
            )
        )
        session.flush()
        assert tenant_row_counts(session, solo.business_id)["saved_answers"] == 1

        reset_demo(session)
        assert tenant_row_counts(session, solo.business_id)["saved_answers"] == 0


def test_reset_leaves_real_businesses_alone(migrated_db):
    # A real Business with every kind of row: chats, Bookings, a Booking Request, log-ins, and a
    # pending invite. Built with the seed code, but with real-looking emails, not the demo ones.
    real_spec = replace(
        SEED_BUSINESSES["team"],
        owner_email="owner@real-shop.example.org",
        technician_emails=("tech@real-shop.example.org",),
    )
    with Session(get_engine()) as session:
        real = seed_business(session, real_spec, GOOD_PASSWORD)
        seed_activity(session, real)
        with tenant_scope(real.business_id):
            team.create_invite(
                session, real.owner, InviteRequest(email="new@real-shop.example.org", roles=[Role.STAFF])
            )
        session.flush()
        before = tenant_row_counts(session, real.business_id)
        assert before["sessions"] > 0 and before["bookings"] > 0 and before["invites"] == 2

        reset_demo(session)
        reset_demo(session)
        session.flush()
        assert tenant_row_counts(session, real.business_id) == before


def test_reset_with_only_one_demo_business(migrated_db):
    with Session(get_engine()) as session:
        seed_business(session, SEED_BUSINESSES["solo"], GOOD_PASSWORD)
        made = reset_demo(session)
        assert set(made) == {"solo", "team"}
        assert tenant_row_counts(session, made["solo"].business_id)["users"] == 1


def test_reset_audits_with_seed_scope(migrated_db, caplog):
    caplog.set_level(logging.INFO, logger="app.core.tenancy")
    with Session(get_engine()) as session:
        reset_demo(session)
    callers = {record.caller for record in caplog.records if record.getMessage() == "system_scope entered"}
    # The demo lookups use the audited "seed" caller (invite accept adds its own line).
    assert "seed" in callers


def test_reset_command_commits_and_prints_links(migrated_db, capsys):
    # The real command commits, so this test cleans up after itself (all tests share one database).
    from app.modules.demo.__main__ import main
    from app.modules.demo.reset import delete_demo

    try:
        assert main(["reset"]) == 0
        assert main(["reset"]) == 0  # a second run works too: it replaces the first demo
        out = capsys.readouterr().out
        assert out.count("seeded 2 demo Businesses") == 2
        assert "solo: /c/" in out
        with Session(get_engine()) as session:
            assert delete_demo(session) == 2  # exactly one copy of each was committed
    finally:
        with Session(get_engine()) as session, session.begin():
            delete_demo(session)


def test_reset_command_needs_the_word_reset():
    from app.modules.demo.__main__ import main

    assert main([]) == 2
    assert main(["seed"]) == 2
