# Migration 0014 (Story 6.5, AR-13): the price_quotes table. A tenant table owned by bookings.
# Constraint names are written out by hand, as in 0009 and 0011. The CHECK text is copied here,
# not imported from app code: old migrations must not change when app code changes later.
# It matches bookings/models.py (PriceQuote).
import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "price_quotes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("service_id", sa.Uuid(), nullable=False),
        sa.Column("price_paise", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_price_quotes"),
        sa.ForeignKeyConstraint(["business_id"], ["businesses.id"], name="fk_price_quotes_business_id_businesses"),
        sa.UniqueConstraint("business_id", "id", name="uq_price_quotes_business_id_id"),
        sa.ForeignKeyConstraint(
            ["business_id", "conversation_id"],
            ["conversations.business_id", "conversations.id"],
            name="fk_price_quotes_business_id_conversations",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["business_id", "service_id"],
            ["services.business_id", "services.id"],
            name="fk_price_quotes_business_id_services",
        ),
        sa.CheckConstraint("price_paise > 0", name="ck_price_quotes_price_valid"),
    )
    op.create_index("ix_price_quotes_business_id_conversation_id", "price_quotes", ["business_id", "conversation_id"])


def downgrade() -> None:
    op.drop_index("ix_price_quotes_business_id_conversation_id", table_name="price_quotes")
    op.drop_table("price_quotes")
