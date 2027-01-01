# The one table of the assistant module (story 10.2): the Owners' questions with their answers.
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.repository import TenantModel


class SavedAnswer(TenantModel):
    """One question and its answer, as the Owner saw it. Never changed after it is saved.

    The result is a picture of that moment: a Booking that is cancelled later does not change it.
    The request is the form (request.py), so a follow-up or "Ask again" can count afresh."""

    __tablename__ = "saved_answers"
    __table_args__ = (
        UniqueConstraint("business_id", "id"),  # the tenant-table rule (core/repository.py)
        ForeignKeyConstraint(["business_id", "membership_id"], ["memberships.business_id", "memberships.id"]),
        # Every read is "this Business's newest answers".
        Index("ix_saved_answers_business_id_asked_at", "business_id", "asked_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    membership_id: Mapped[uuid.UUID]  # the Owner who asked
    asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # the Business clock's "now"
    question: Mapped[str]  # phone numbers hidden
    request: Mapped[dict[str, Any]] = mapped_column(JSONB)  # a ReportRequest; keeps "last_month", not its dates
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)  # an AnswerOut without `words`
    words: Mapped[str | None]  # the AI's checked sentences; None = it gave none that we may show
