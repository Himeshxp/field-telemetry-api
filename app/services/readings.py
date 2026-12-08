import base64
import binascii
from datetime import datetime, timedelta

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from app.models import Device, Reading
from app.schemas.reports import Gap, ReadingOut, ReadingPage, UtcDatetime


class ReadingCursor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: str
    start: UtcDatetime | None
    end: UtcDatetime | None
    ts: UtcDatetime
    seq: int = Field(strict=True, ge=-(2**63), lt=2**63)


def get_device(db: Session, device_id: str) -> Device:
    device = db.get(Device, device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="Device not found")
    return device


def list_readings(
    db: Session, device_id: str, start: datetime | None, end: datetime | None,
    limit: int, cursor: str | None,
) -> ReadingPage:
    get_device(db, device_id)
    if start is not None and end is not None and start >= end:
        raise HTTPException(status_code=422, detail="from must be earlier than to")

    query = select(Reading).where(Reading.device_id == device_id)
    if start is not None:
        query = query.where(Reading.ts >= start)
    if end is not None:
        query = query.where(Reading.ts < end)
    if cursor is not None:
        try:
            payload = base64.b64decode(cursor.encode("ascii"), altchars=b"-_", validate=True)
            position = ReadingCursor.model_validate_json(payload)
        except (ValueError, UnicodeError, binascii.Error, ValidationError):
            raise HTTPException(status_code=422, detail="Invalid reading cursor") from None
        if (position.device_id, position.start, position.end) != (device_id, start, end):
            raise HTTPException(status_code=422, detail="Cursor does not match this device and date range")
        query = query.where(tuple_(Reading.ts, Reading.seq) > (position.ts, position.seq))

    rows = list(db.scalars(query.order_by(Reading.ts, Reading.seq).limit(limit + 1)))
    page = ReadingPage(items=[ReadingOut.model_validate(row) for row in rows[:limit]])
    if len(rows) > limit:
        last = page.items[-1]
        position = ReadingCursor(device_id=device_id, start=start, end=end, ts=last.ts, seq=last.seq)
        page.next_cursor = base64.urlsafe_b64encode(position.model_dump_json().encode()).decode()
    return page


def find_gaps(db: Session, device_id: str) -> list[Gap]:
    get_device(db, device_id)
    timestamps = db.scalars(
        select(Reading.ts).where(Reading.device_id == device_id)
        .order_by(Reading.ts, Reading.seq).execution_options(yield_per=1000)
    )
    gaps = []
    previous = None
    for timestamp in timestamps:
        if previous is not None and timestamp - previous > timedelta(minutes=30):
            # Count complete 15-minute intervals; ignore a partial trailing interval.
            missing = (timestamp - previous) // timedelta(minutes=15) - 1
            gaps.append(Gap(start=previous, end=timestamp, missing_readings=missing))
        previous = timestamp
    return gaps
