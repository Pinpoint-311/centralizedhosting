"""Regional console: members, agreements, settings and front-door tokens

Four new tables, used only when REGIONAL_ROLE=host (the regional console) and
empty on every other instance, so every install keeps one schema. See
docs/design/regional-console.md.

Expand only: nothing existing changes, so the previous build runs unaffected.

Revision ID: f7c9e1a3b5d8
Revises: e2a4c6e8f0b3
"""
import sqlalchemy as sa
from alembic import op

revision = "f7c9e1a3b5d8"
down_revision = "e2a4c6e8f0b3"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "regional_members",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("slug", sa.String(41), nullable=False, unique=True),
        sa.Column("kind", sa.String(16), nullable=False, server_default="member"),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("municipality", sa.String(200), nullable=True),
        sa.Column("is_host_agency", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("base_url", sa.String(500), nullable=True),
        sa.Column("public_url", sa.String(500), nullable=True),
        sa.Column("color", sa.String(7), nullable=False, server_default="#6366f1"),
        sa.Column("phone", sa.String(50), nullable=True),
        sa.Column("email", sa.String(255), nullable=True),
        sa.Column("website", sa.String(500), nullable=True),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("tool_name", sa.String(200), nullable=True),
        sa.Column("tool_url", sa.String(500), nullable=True),
        sa.Column("aliases", sa.JSON(), nullable=False),
        sa.Column("road_categories", sa.JSON(), nullable=False),
        sa.Column("seal_url", sa.String(500), nullable=True),
        sa.Column("api_key_encrypted", sa.Text(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('member', 'non_member', 'agency')", name="ck_regional_members_kind"),
    )
    op.create_table(
        "regional_agreements",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("member_id", sa.Integer(), sa.ForeignKey("regional_members.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("signed_on", sa.DateTime(timezone=True), nullable=True),
        sa.Column("renews_on", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("document", sa.LargeBinary(), nullable=True),
        sa.Column("document_name", sa.String(255), nullable=True),
        sa.Column("updated_by", sa.String(100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('draft', 'active', 'expired', 'ended')", name="ck_regional_agreements_status"),
    )
    op.create_table(
        "regional_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("updated_by", sa.String(100), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_table(
        "regional_hub_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("label", sa.String(100), nullable=True),
        sa.Column("token_prefix", sa.String(16), nullable=False, index=True),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("created_by", sa.String(100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade():
    op.drop_table("regional_hub_tokens")
    op.drop_table("regional_settings")
    op.drop_table("regional_agreements")
    op.drop_table("regional_members")
