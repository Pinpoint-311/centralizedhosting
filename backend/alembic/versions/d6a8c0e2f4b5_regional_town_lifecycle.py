"""Regional town lifecycle: regional_members.hosting, regional_operations.payload

A host sets up, suspends, resumes and retires the towns it runs from the
regional console (docs/design/regional-operations.md, "Part 2: town
lifecycle"). One nullable JSON column on regional_members (the town's hosting
state; null for every existing member), one nullable JSON column on
regional_operations (what a provision needs), and four more kinds allowed by
the kind check (provision, suspend, resume, decommission).

Expand only: both columns are nullable and the ORM does not map them
(models.RegionalMember, models.RegionalOperation), so the previous build runs
on the new schema and this build on the old one (app/services/regional_hosting
asks app/db/schema_features first). The check is widened, never narrowed: the
previous build writes only kinds the new check still allows.

Revision ID: d6a8c0e2f4b5
Revises: c4e6a8b0d2f3
"""
import sqlalchemy as sa
from alembic import op

revision = "d6a8c0e2f4b5"
down_revision = "c4e6a8b0d2f3"
branch_labels = None
depends_on = None

OLD_KINDS = "kind IN ('upgrade', 'rollback', 'restart', 'recovery_link')"
NEW_KINDS = ("kind IN ('upgrade', 'rollback', 'restart', 'recovery_link', "
             "'provision', 'suspend', 'resume', 'decommission')")


def upgrade():
    op.add_column("regional_members", sa.Column("hosting", sa.JSON(), nullable=True))
    op.add_column("regional_operations", sa.Column("payload", sa.JSON(), nullable=True))
    op.drop_constraint("ck_regional_operations_kind", "regional_operations", type_="check")
    op.create_check_constraint("ck_regional_operations_kind", "regional_operations", NEW_KINDS)


def downgrade():
    # Rows of the new kinds cannot satisfy the old check: they go first.
    op.execute("DELETE FROM regional_operations WHERE kind IN ('provision', 'suspend', 'resume', 'decommission')")
    op.drop_constraint("ck_regional_operations_kind", "regional_operations", type_="check")
    op.create_check_constraint("ck_regional_operations_kind", "regional_operations", OLD_KINDS)
    op.drop_column("regional_operations", "payload")
    op.drop_column("regional_members", "hosting")
