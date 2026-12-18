# Migration 0016 (issue #125): a second booking in the same chat.
# - conversations.booking_round_started_at: when the chat's CURRENT booking round started
#   (agent_chat.start_new_booking). NULL = the first round, which starts with the chat.
#   Bookings and Price quotes made before it no longer count for the chat's step or Chat Page.
#   Set with the database clock (now()), the same clock as bookings.created_at.
import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("booking_round_started_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("conversations", "booking_round_started_at")
