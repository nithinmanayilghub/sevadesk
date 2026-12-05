# Migration 0013 (Story 6.4): the booking details the Agent collects in a chat (FR-16).
# - conversations.name: the name given in THIS chat. Kept here, not only on the Customer, so a
#   phone that matches another Customer never tells the Agent "we already know your name" (AR-10).
# - conversations.address, conversations.problem: for the job this chat is about.
# - conversations.service_id: the Service chosen. A composite foreign key, like every tenant
#   link (AD-3): it can only point at a Service of the same Business.
# The phone lives on customers.phone (migration 0012). All four are NULL until collected.
import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("name", sa.Text(), nullable=True))
    op.add_column("conversations", sa.Column("address", sa.Text(), nullable=True))
    op.add_column("conversations", sa.Column("problem", sa.Text(), nullable=True))
    op.add_column("conversations", sa.Column("service_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_conversations_business_id_services",
        "conversations",
        "services",
        ["business_id", "service_id"],
        ["business_id", "id"],
    )


def downgrade() -> None:
    op.drop_constraint("fk_conversations_business_id_services", "conversations", type_="foreignkey")
    op.drop_column("conversations", "service_id")
    op.drop_column("conversations", "problem")
    op.drop_column("conversations", "address")
    op.drop_column("conversations", "name")
