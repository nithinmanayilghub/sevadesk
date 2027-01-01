# Reads and writes of saved_answers (story 10.2). The base class adds the tenant filter to each one.
import uuid
from datetime import datetime

from sqlalchemy import select

from app.core.repository import TenantRepository
from app.core.tenancy import current_business_id
from app.modules.assistant.models import SavedAnswer

# Each Business keeps its newest 100 answers.
MAX_SAVED = 100

# One order for every method. The id breaks a tie, so "the newest" is always the same row.
_NEWEST_FIRST = (SavedAnswer.asked_at.desc(), SavedAnswer.id.desc())


class SavedAnswerRepository(TenantRepository[SavedAnswer]):
    model = SavedAnswer

    def newest(self) -> list[SavedAnswer]:
        """The answers of this Business, the newest first. At most MAX_SAVED."""
        return list(self.session.scalars(self._select().order_by(*_NEWEST_FIRST).limit(MAX_SAVED)))

    def newest_of(self, membership_id: uuid.UUID, since: datetime) -> SavedAnswer | None:
        """This member's newest answer, asked at `since` or later."""
        answers = self._select().where(SavedAnswer.membership_id == membership_id, SavedAnswer.asked_at >= since)
        return self.session.scalars(answers.order_by(*_NEWEST_FIRST).limit(1)).one_or_none()

    def trim(self) -> None:
        """Delete all but the newest MAX_SAVED answers of this Business."""
        keep = (
            select(SavedAnswer.id)
            .where(SavedAnswer.business_id == current_business_id())
            .order_by(*_NEWEST_FIRST)
            .limit(MAX_SAVED)
        )
        self.delete_where(SavedAnswer.id.not_in(keep))
