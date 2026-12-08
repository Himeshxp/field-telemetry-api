"""Create farm topology, readings, and rejection history."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "farms",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False, unique=True),
        sa.Column("timezone", sa.String(100), nullable=False),
        sa.Column("gateway_key", sa.String(255), nullable=False, unique=True),
    )
    op.create_table(
        "zones",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("farm_id", sa.Integer(), sa.ForeignKey("farms.id"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("area_hectares", sa.Float(), nullable=False),
        sa.UniqueConstraint("farm_id", "name", name="uq_zones_farm_name"),
        sa.CheckConstraint("area_hectares > 0 AND area_hectares < 'Infinity'::float8", name="ck_zone_area"),
    )
    op.create_index("ix_zones_farm_id", "zones", ["farm_id"])
    op.create_table(
        "devices",
        sa.Column("id", sa.String(100), primary_key=True),
        sa.Column("zone_id", sa.Integer(), sa.ForeignKey("zones.id"), nullable=False),
        sa.Column("type", sa.String(30), nullable=False),
        sa.CheckConstraint("type IN ('flow_meter', 'soil_moisture')", name="ck_device_type"),
    )
    op.create_index("ix_devices_zone_id", "devices", ["zone_id"])
    op.create_table(
        "readings",
        sa.Column("device_id", sa.String(100), sa.ForeignKey("devices.id"), primary_key=True),
        sa.Column("seq", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.CheckConstraint("value >= 0 AND value <= 2000", name="ck_reading_value"),
    )
    op.create_index("ix_readings_device_ts_seq", "readings", ["device_id", "ts", "seq"])
    op.create_table(
        "rejections",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("farm_id", sa.Integer(), sa.ForeignKey("farms.id"), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("raw_payload", postgresql.JSONB(none_as_null=False), nullable=False),
        sa.Column("reason", sa.String(40), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.UniqueConstraint("farm_id", "fingerprint", name="uq_rejections_farm_fingerprint"),
    )
    op.create_index("ix_rejections_farm_received", "rejections", ["farm_id", "received_at", "id"])
    op.create_index("ix_rejections_farm_reason", "rejections", ["farm_id", "reason"])


def downgrade():
    op.drop_table("rejections")
    op.drop_table("readings")
    op.drop_table("devices")
    op.drop_table("zones")
    op.drop_table("farms")
