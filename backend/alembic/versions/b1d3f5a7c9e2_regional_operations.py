"""Regional operations: the host's queue, a member's grants, account end dates

Two new tables used only by the regional console (REGIONAL_ROLE=host):
regional_operations (upgrade, rollback, restart or recovery link the host
asked for, approved by a second admin, run by the host operator) and
regional_operation_steps. Two columns on regional_partnership (the member's
"host may operate" switch, with a server default of false, and its recovery
contact) and one nullable column on users (an account's end date). See
docs/design/regional-operations.md.

Expand only: the new columns are nullable or carry a server default, and the
ORM does not map them (models.RegionalPartnership, models.User), so the
previous build runs on the new schema and this build on the old one.

Revision ID: b1d3f5a7c9e2
Revises: a8d0f2b4c6e1
"""
import sqlalchemy as sa
from alembic import op

revision = "b1d3f5a7c9e2"
down_revision = "a8d0f2b4c6e1"
branch_labels = None
depends_on = None

OPEN = "status IN ('pending_approval', 'approved', 'running')"


def upgrade():
    op.create_table(
        "regional_operations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("member_id", sa.Integer(), sa.ForeignKey("regional_members.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("tag", sa.String(128), nullable=True),
        sa.Column("reason", sa.String(500), nullable=True),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending_approval"),
        sa.Column("requested_by", sa.String(100), nullable=False),
        sa.Column("approved_by", sa.String(100), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", sa.String(32), nullable=True),
        sa.Column("message", sa.String(1000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('upgrade', 'rollback', 'restart', 'recovery_link')",
                           name="ck_regional_operations_kind"),
    )
    # One open operation per member: two admins filing at once cannot both win.
    op.create_index("uq_regional_operations_one_open", "regional_operations", ["member_id"], unique=True,
                    postgresql_where=sa.text(OPEN), sqlite_where=sa.text(OPEN))
    op.create_table(
        "regional_operation_steps",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("operation_id", sa.Integer(), sa.ForeignKey("regional_operations.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("step", sa.String(50), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("detail", sa.String(1000), nullable=True),
    )
    op.add_column("regional_partnership", sa.Column("host_operations", sa.Boolean(), nullable=False,
                                                    server_default=sa.false()))
    op.add_column("regional_partnership", sa.Column("recovery_email", sa.String(255), nullable=True))
    op.add_column("users", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("users", "expires_at")
    op.drop_column("regional_partnership", "recovery_email")
    op.drop_column("regional_partnership", "host_operations")
    op.drop_table("regional_operation_steps")
    op.drop_table("regional_operations")
