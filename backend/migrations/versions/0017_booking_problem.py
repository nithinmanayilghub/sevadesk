# Migration 0017 (Story 9.1, FR-32): a job keeps its own copy of the problem.
# - bookings.problem: copied from the chat when the Booking is saved, like bookings.address.
#   NULL = nothing was saved: a phone-in Booking, or a Booking made before this story.
import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("bookings", sa.Column("problem", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("bookings", "problem")
