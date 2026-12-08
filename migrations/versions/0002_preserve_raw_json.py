"""Preserve arbitrary JSON rejection payloads, including escaped null characters."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("rejections", "raw_payload", type_=sa.JSON(),
                    existing_type=postgresql.JSONB(), postgresql_using="raw_payload::json")


def downgrade():
    # PostgreSQL refuses this cast if raw JSON contains characters unsupported by JSONB.
    op.alter_column("rejections", "raw_payload", type_=postgresql.JSONB(),
                    existing_type=sa.JSON(), postgresql_using="raw_payload::jsonb")
