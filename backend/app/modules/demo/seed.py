# The seed (Story 7.1): turns one fake SeedBusiness (data.py) into real rows.
#
# It uses only the modules' public functions, the same ones the API routes call, so a seeded
# Business passes every rule a real one passes (AD-2). It never commits: the caller owns the
# transaction (AD-15). Evals seed a fresh test database; a second run on the same database
# raises EmailTaken (the Epic 8 demo reset must handle that).
import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.tenancy import system_scope, tenant_scope
from app.modules.accounts import service as accounts_service
from app.modules.accounts import team
from app.modules.accounts.schemas import Actor, InviteRequest, Role
from app.modules.business import service as business_service
from app.modules.business.schemas import DayIn, ServiceIn, SignupRequest, WeekIn
from app.modules.demo.data import SeedBusiness


@dataclass(frozen=True)
class SeededBusiness:
    """What the seed made: the Business id, each Service's id by its name, and the Owner
    (as the API sees them after log-in), so callers can act as the Owner."""

    key: str  # "solo", "team" or "full": which SeedBusiness this is
    business_id: uuid.UUID
    service_ids: dict[str, uuid.UUID]
    owner: Actor


def seed_business(session: Session, spec: SeedBusiness, password: str) -> SeededBusiness:
    """Make one fake Business with its Owner, Services, Working Hours and Technicians.

    password: the log-in password for every seeded person. The caller passes it in, so no
    password lives in the code."""
    # Audit (AR-6): the log then shows that a seed made this Business, not a real sign-up.
    # ONLY sign-up runs here: a wider scope would let a wrong global lookup pass silently.
    with system_scope("seed"):
        signup, token = business_service.sign_up(
            session, SignupRequest(business_name=spec.name, email=spec.owner_email, password=password)
        )
    # The Owner, as the API would see them after log-in: needed for the Role checks below.
    owner = accounts_service.resolve_session(session, token)

    with tenant_scope(signup.business_id):
        service_ids = {}
        for service in spec.services:
            created = business_service.create_service(
                session,
                owner,
                ServiceIn(
                    name=service.name,
                    duration_minutes=service.duration_minutes,
                    price_paise=service.price_paise,
                    is_active=True,
                ),
            )
            service_ids[service.name] = created.service_id

        open_day = DayIn(start_time=spec.opens, end_time=spec.closes)
        week = {day: (open_day if day in spec.open_days else None) for day in WeekIn.model_fields}
        business_service.replace_working_hours(session, owner, WeekIn(**week))

        # A Technician joins the way a real one does: the Owner invites, the Technician accepts.
        for email in spec.technician_emails:
            invite = team.create_invite(session, owner, InviteRequest(email=email, roles=[Role.TECHNICIAN]))
            accounts_service.accept_invite(session, invite.token, password)

    return SeededBusiness(key=spec.key, business_id=signup.business_id, service_ids=service_ids, owner=owner)
