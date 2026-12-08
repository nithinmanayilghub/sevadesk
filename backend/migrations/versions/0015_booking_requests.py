# Migration 0015 (Story 6.6, AR-14): what a Booking Request needs.
# - bookings.quote_id: the accepted Price quote the request came from. UNIQUE, so a repeated
#   Slot tap can never make a second Booking (AR-14). NULLs never clash: a phone-in Booking or
#   a team booking has no quote. A composite foreign key, like every tenant link (AD-3).
# - bookings.address: copied from the chat when the request is made (the team needs it).
# - bookings.visitor_token_id, bookings.client_ip_hash: who asked, for the anti-hoarding counts
#   (open requests per browser and per IP). Only a one-way SHA-256 hash of the IP, never the IP.
# - conversations.client_ip_hash: the hash of the IP of the chat's newest Customer send.
# Constraint names are written out by hand, as in 0013 and 0014.
import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("bookings", sa.Column("quote_id", sa.Uuid(), nullable=True))
    op.add_column("bookings", sa.Column("address", sa.Text(), nullable=True))
    op.add_column("bookings", sa.Column("visitor_token_id", sa.Uuid(), nullable=True))
    op.add_column("bookings", sa.Column("client_ip_hash", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_bookings_business_id_price_quotes",
        "bookings",
        "price_quotes",
        ["business_id", "quote_id"],
        ["business_id", "id"],
    )
    op.create_unique_constraint("uq_bookings_quote_id", "bookings", ["quote_id"])
    op.create_foreign_key(
        "fk_bookings_business_id_visitor_tokens",
        "bookings",
        "visitor_tokens",
        ["business_id", "visitor_token_id"],
        ["business_id", "id"],
    )
    op.add_column("conversations", sa.Column("client_ip_hash", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("conversations", "client_ip_hash")
    op.drop_constraint("fk_bookings_business_id_visitor_tokens", "bookings", type_="foreignkey")
    op.drop_constraint("uq_bookings_quote_id", "bookings", type_="unique")
    op.drop_constraint("fk_bookings_business_id_price_quotes", "bookings", type_="foreignkey")
    op.drop_column("bookings", "client_ip_hash")
    op.drop_column("bookings", "visitor_token_id")
    op.drop_column("bookings", "address")
    op.drop_column("bookings", "quote_id")
