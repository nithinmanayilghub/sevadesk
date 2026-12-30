# Migration 0019 (Story 9.3, FR-34): messages.is_notice.
# True = a system line that tells the Customer something but answers nothing ("On the way: ...").
# Old rows get False: they count as a reply, exactly as before.
import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("is_notice", sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade() -> None:
    op.drop_column("messages", "is_notice")
