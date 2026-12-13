# The seed (Story 7.1): it builds the fake eval Businesses through module front doors.
# No test commits: closing the session rolls everything back, so the fixed seed emails
# never clash between tests.
import logging
from datetime import date

from sqlalchemy.orm import Session
from tests.integration.conftest import GOOD_PASSWORD

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.accounts import service as accounts_service
from app.modules.business import service as business_service
from app.modules.demo.data import SEED_BUSINESSES
from app.modules.demo.seed import seed_business

MONDAY = date(2026, 12, 14)
SUNDAY = date(2026, 12, 20)


def test_seed_builds_both_businesses(migrated_db):
    with Session(get_engine()) as session:
        solo = seed_business(session, SEED_BUSINESSES["solo"], GOOD_PASSWORD)
        team = seed_business(session, SEED_BUSINESSES["team"], GOOD_PASSWORD)
        assert solo.business_id != team.business_id

        with tenant_scope(team.business_id):
            active = {s.name: s.price_paise for s in business_service.list_active_services(session)}
            assert active == {"Tap repair": 19900, "Fan installation": 34900, "Bathroom deep cleaning": 149900}
            assert set(team.service_ids) == set(active)
            # The Owner + 2 invited Technicians (the Owner also has the technician Role).
            assert len(accounts_service.active_technician_ids(session)) == 3
            hours = business_service.open_hours(session, [MONDAY, SUNDAY])
            assert hours[MONDAY] is not None
            assert hours[SUNDAY] is None  # closed on Sunday

        with tenant_scope(solo.business_id):
            assert len(accounts_service.active_technician_ids(session)) == 1  # the Owner alone


def test_seed_writes_one_audit_line(migrated_db, caplog):
    caplog.set_level(logging.INFO, logger="app.core.tenancy")
    with Session(get_engine()) as session:
        seed_business(session, SEED_BUSINESSES["solo"], GOOD_PASSWORD)
    callers = [record.caller for record in caplog.records if record.getMessage() == "system_scope entered"]
    assert callers.count("seed") == 1
