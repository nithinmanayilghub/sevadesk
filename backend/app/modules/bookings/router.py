# HTTP routes of the bookings module.
# - GET /api/v1/bookings/slots: the free Slots of one Service (story 5.1, FR-17).
#   Owner and Staff only; the Role check lives in service.py.
# - GET /api/v1/bookings/options: the booking form's Services and Technicians (story 5.2).
# - POST /api/v1/bookings/{id}/cancel and /complete: move a confirmed Booking (story 5.3, FR-27).
#   409 = it was already cancelled or completed (AR-14).
import uuid

from fastapi import APIRouter

from app.core.db import SessionDep
from app.core.errors import ErrorEnvelope
from app.modules.accounts.dependencies import ActorDep
from app.modules.bookings import service
from app.modules.bookings.schemas import BookingOptionsOut, BookingOut, FreeSlotsOut

router = APIRouter(prefix="/api/v1/bookings")

# Listed so the OpenAPI schema (and so the frontend types) know the error shape.
_ERROR = {"model": ErrorEnvelope}


@router.get(
    "/slots",
    operation_id="list_free_slots",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 422: _ERROR},
)
def list_free_slots(service_id: uuid.UUID, session: SessionDep, actor: ActorDep) -> FreeSlotsOut:
    return service.list_free_slots(session, actor, service_id)


@router.get(
    "/options",
    operation_id="get_booking_options",
    responses={401: _ERROR, 403: _ERROR},
)
def get_booking_options(session: SessionDep, actor: ActorDep) -> BookingOptionsOut:
    return service.booking_options(session, actor)


@router.post(
    "/{booking_id}/cancel",
    operation_id="cancel_booking",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 409: _ERROR, 422: _ERROR},
)
def cancel_booking(booking_id: uuid.UUID, session: SessionDep, actor: ActorDep) -> BookingOut:
    return service.cancel_booking(session, actor, booking_id)


@router.post(
    "/{booking_id}/complete",
    operation_id="complete_booking",
    responses={401: _ERROR, 403: _ERROR, 404: _ERROR, 409: _ERROR, 422: _ERROR},
)
def complete_booking(booking_id: uuid.UUID, session: SessionDep, actor: ActorDep) -> BookingOut:
    return service.complete_booking(session, actor, booking_id)
