from datetime import datetime

from sqlalchemy import (
    BigInteger, CheckConstraint, DateTime, Float, ForeignKey, Index,
    Integer, JSON, String, UniqueConstraint, func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Farm(Base):
    __tablename__ = "farms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    timezone: Mapped[str] = mapped_column(String(100))
    gateway_key: Mapped[str] = mapped_column(String(255), unique=True)
    zones: Mapped[list["Zone"]] = relationship(back_populates="farm")


class Zone(Base):
    __tablename__ = "zones"
    __table_args__ = (
        UniqueConstraint("farm_id", "name", name="uq_zones_farm_name"),
        CheckConstraint("area_hectares > 0 AND area_hectares < 'Infinity'::float8", name="ck_zone_area"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    area_hectares: Mapped[float] = mapped_column(Float)
    farm: Mapped[Farm] = relationship(back_populates="zones")
    devices: Mapped[list["Device"]] = relationship(back_populates="zone")


class Device(Base):
    __tablename__ = "devices"
    __table_args__ = (
        CheckConstraint("type IN ('flow_meter', 'soil_moisture')", name="ck_device_type"),
    )

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    zone_id: Mapped[int] = mapped_column(ForeignKey("zones.id"), index=True)
    type: Mapped[str] = mapped_column(String(30))
    zone: Mapped[Zone] = relationship(back_populates="devices")
    readings: Mapped[list["Reading"]] = relationship(back_populates="device")


class Reading(Base):
    __tablename__ = "readings"
    __table_args__ = (
        CheckConstraint("value >= 0 AND value <= 2000", name="ck_reading_value"),
        Index("ix_readings_device_ts_seq", "device_id", "ts", "seq"),
    )

    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id"), primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    value: Mapped[float] = mapped_column(Float)
    device: Mapped[Device] = relationship(back_populates="readings")


class Rejection(Base):
    __tablename__ = "rejections"
    __table_args__ = (
        UniqueConstraint("farm_id", "fingerprint", name="uq_rejections_farm_fingerprint"),
        Index("ix_rejections_farm_received", "farm_id", "received_at", "id"),
        Index("ix_rejections_farm_reason", "farm_id", "reason"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # JSON preserves escaped characters (including \u0000) that JSONB cannot store.
    raw_payload: Mapped[object] = mapped_column(JSON(none_as_null=False), nullable=False)
    reason: Mapped[str] = mapped_column(String(40))
    fingerprint: Mapped[str] = mapped_column(String(64))
