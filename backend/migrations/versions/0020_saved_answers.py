# Migration 0020 (Story 10.2): the saved_answers table. A tenant table owned by assistant.
# Constraint names are written out by hand, as in 0014. It matches assistant/models.py (SavedAnswer).
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "saved_answers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("question", sa.String(), nullable=False),
        sa.Column("request", JSONB(), nullable=False),
        sa.Column("result", JSONB(), nullable=False),
        sa.Column("words", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_saved_answers"),
        sa.ForeignKeyConstraint(["business_id"], ["businesses.id"], name="fk_saved_answers_business_id_businesses"),
        sa.UniqueConstraint("business_id", "id", name="uq_saved_answers_business_id_id"),
        sa.ForeignKeyConstraint(
            ["business_id", "membership_id"],
            ["memberships.business_id", "memberships.id"],
            name="fk_saved_answers_business_id_memberships",
        ),
    )
    op.create_index("ix_saved_answers_business_id_asked_at", "saved_answers", ["business_id", "asked_at"])


def downgrade() -> None:
    op.drop_index("ix_saved_answers_business_id_asked_at", table_name="saved_answers")
    op.drop_table("saved_answers")
