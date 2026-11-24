"""Regional transfers: link tokens, a member's partnership switches, transfer records

Two nullable columns on regional_members (the console keeps the hash of each
member's link token) and two new tables used only when REGIONAL_ROLE=member:
regional_partnership (one row: the front door's address, the encrypted link
token and the send/accept switches) and request_transfers (one row per
transfer, on each side). See docs/design/regional-transfers.md.

Expand only: nothing existing changes, so the previous build runs unaffected.

Revision ID: a8d0f2b4c6e1
Revises: f7c9e1a3b5d8
"""
import sqlalchemy as sa
from alembic import op

revision = "a8d0f2b4c6e1"
down_revision = "f7c9e1a3b5d8"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("regional_members", sa.Column("link_token_prefix", sa.String(16), nullable=True))
    op.add_column("regional_members", sa.Column("link_token_hash", sa.String(64), nullable=True))
    op.create_table(
        "regional_partnership",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("frontdoor_url", sa.String(500), nullable=True),
        sa.Column("link_token_encrypted", sa.Text(), nullable=True),
        sa.Column("sends_transfers", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("accepts_transfers", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_by", sa.String(100), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_table(
        "request_transfers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("service_request_id", sa.Integer(), sa.ForeignKey("service_requests.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("direction", sa.String(3), nullable=False),
        sa.Column("other_agency", sa.String(200), nullable=False),
        sa.Column("other_request_id", sa.String(100), nullable=True),
        sa.Column("other_tracking_url", sa.String(500), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("direction IN ('out', 'in')", name="ck_request_transfers_direction"),
    )
    # At most one outgoing transfer per request: two staff pressing Send at
    # once must not file the report twice (the second insert fails).
    op.create_index("uq_request_transfers_one_out", "request_transfers", ["service_request_id"], unique=True,
                    postgresql_where=sa.text("direction = 'out'"), sqlite_where=sa.text("direction = 'out'"))


def downgrade():
    op.drop_table("request_transfers")
    op.drop_table("regional_partnership")
    op.drop_column("regional_members", "link_token_hash")
    op.drop_column("regional_members", "link_token_prefix")
