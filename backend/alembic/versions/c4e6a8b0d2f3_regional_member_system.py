"""Regional members on another system: regional_members.system

One nullable JSON column on regional_members. Null is a Pinpoint member, as
before; otherwise the other system the town runs and how the front door shows
it, e.g. {"provider": "seeclickfix", "portal_url": ..., "organizations": [...]}.
See docs/design/regional-console.md ("Members on other systems").

Expand only: the column is nullable and the ORM does not map it
(models.RegionalMember), so the previous build runs on the new schema and this
build on the old one (app/api/regional.py asks app/db/schema_features first).

Revision ID: c4e6a8b0d2f3
Revises: b1d3f5a7c9e2
"""
import sqlalchemy as sa
from alembic import op

revision = "c4e6a8b0d2f3"
down_revision = "b1d3f5a7c9e2"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("regional_members", sa.Column("system", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("regional_members", "system")
