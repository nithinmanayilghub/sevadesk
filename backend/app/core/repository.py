# The tenant-scoped base repository (AD-3).
# Every tenant table inherits TenantModel; every tenant repository extends TenantRepository.
# The base adds "WHERE business_id = <current Business>" to every query and sets
# business_id on every insert. Repository methods never take business_id from callers.
#
# A new tenant table must also (checked by tests/integration/test_tenant_schema.py):
# - have UniqueConstraint("business_id", "id"), and
# - link to another tenant table with BOTH columns:
#   ForeignKeyConstraint(["business_id", "x_id"], ["x.business_id", "x.id"]).
#   Then the database itself refuses a row that points into another Business.
import uuid
from typing import Any

from sqlalchemy import ColumnElement, ForeignKey, Select, delete, select, update
from sqlalchemy.orm import InstrumentedAttribute, Mapped, Session, mapped_column

from app.core.db import Base
from app.core.errors import NotFound
from app.core.tenancy import current_business_id


class TenantModel(Base):
    """Base for tables that belong to one Business."""

    __abstract__ = True

    # A string FK ("businesses.id"), so core does not import the business module.
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id"))


class TenantRepository[ModelT: TenantModel]:
    model: type[ModelT]  # each subclass sets its model, e.g. model = Membership

    def __init__(self, session: Session):
        self.session = session

    def _select(self) -> Select[tuple[ModelT]]:
        # The one place the tenant filter is added. Subclass queries start here.
        return select(self.model).where(self.model.business_id == current_business_id())

    def get(self, id: uuid.UUID) -> ModelT | None:
        return self.session.scalars(self._select().where(self.model.id == id)).one_or_none()

    def get_or_raise(self, id: uuid.UUID) -> ModelT:
        # get() already hides other Businesses' rows, so "missing" and "not yours" look the same.
        row = self.get(id)
        if row is None:
            raise NotFound()
        return row

    def delete_where(self, *conditions: ColumnElement[bool]) -> int:
        """Delete this Business's rows that match ALL conditions, in one DELETE statement.

        The tenant filter is added here, like in _select, so a delete can never reach another
        Business's rows. Returns how many rows were deleted.
        """
        statement = delete(self.model).where(self.model.business_id == current_business_id(), *conditions)
        return self.session.execute(statement).rowcount

    def update_where(self, values: dict[str, object], *conditions: ColumnElement[bool]) -> int:
        """Set `values` on this Business's rows that match ALL conditions, in one UPDATE statement.

        The tenant filter is added here, like in delete_where. Returns how many rows changed.
        A condition on the old value (e.g. state == 'confirmed') makes it a guarded update:
        the check and the write are one step, so nobody can change the row in between.
        """
        statement = (
            update(self.model).where(self.model.business_id == current_business_id(), *conditions).values(**values)
        )
        return self.session.execute(statement).rowcount

    def update_returning(
        self, values: dict[str, object], returning: InstrumentedAttribute, *conditions: ColumnElement[bool]
    ) -> list[Any]:
        """Like update_where, but returns one column of every row it changed (UPDATE … RETURNING).

        One statement: the rows it reports are exactly the rows it changed, with no second
        read in between. The tenant filter is added here too.
        """
        statement = (
            update(self.model)
            .where(self.model.business_id == current_business_id(), *conditions)
            .values(**values)
            .returning(returning)
        )
        return list(self.session.scalars(statement))

    def add(self, row: ModelT) -> ModelT:
        # Always the current Business: a caller cannot choose another one.
        row.business_id = current_business_id()
        self.session.add(row)
        # flush sends the INSERT now, so row.id is filled and constraint errors show here.
        self.session.flush()
        return row
