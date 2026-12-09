from datetime import date, datetime, timezone
from typing import Annotated, Any

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field


def as_utc(value: datetime) -> datetime:
    try:
        return value.astimezone(timezone.utc)
    except OverflowError:
        raise ValueError("Timestamp is outside the supported UTC range") from None


UtcDatetime = Annotated[AwareDatetime, AfterValidator(as_utc)]


class ReadingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    device_id: str
    seq: int
    ts: UtcDatetime
    value: float


class ReadingPage(BaseModel):
    items: list[ReadingOut]
    next_cursor: str | None = None


class Gap(BaseModel):
    start: UtcDatetime = Field(serialization_alias="from")
    end: UtcDatetime = Field(serialization_alias="to")
    missing_readings: int


class DailyRollup(BaseModel):
    date: date
    water_litres: float
    avg_moisture: float | None
    min_moisture: float | None
    completeness: dict[str, float]


class IrrigationEvent(BaseModel):
    device_id: str
    start: UtcDatetime
    end: UtcDatetime
    readings: int
    total_litres: float


class RejectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    farm_id: int
    received_at: UtcDatetime
    raw_payload: Any
    reason: str


class RejectionPage(BaseModel):
    items: list[RejectionOut]
    next_after_id: int | None = None
