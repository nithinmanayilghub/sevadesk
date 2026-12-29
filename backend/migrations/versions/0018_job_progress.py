# Migration 0018 (Story 9.2, FR-33): when each step of a job happened.
# - bookings.on_the_way_at, started_at: the Technician's taps on the Jobs page.
# - bookings.completed_at: when the Booking became completed (Jobs page or Calendar).
# NULL = the step was skipped, or did not happen yet, or the Booking is older than this story.
import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

STEP_TIMES = ("on_the_way_at", "started_at", "completed_at")


def upgrade() -> None:
    for name in STEP_TIMES:
        op.add_column("bookings", sa.Column(name, sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for name in reversed(STEP_TIMES):
        op.drop_column("bookings", name)
