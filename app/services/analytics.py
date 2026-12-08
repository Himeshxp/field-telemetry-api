from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import Date, Numeric, cast, func, select
from sqlalchemy.orm import Session

from app.models import Device, Reading, Zone
from app.schemas.reports import DailyRollup, IrrigationEvent


def get_zone(db: Session, zone_id: int) -> Zone:
    zone = db.get(Zone, zone_id)
    if zone is None:
        raise HTTPException(status_code=404, detail="Zone not found")
    return zone


def utc_date_window(zone: Zone, start: date, end: date) -> tuple[datetime, datetime]:
    if start > end:
        raise HTTPException(status_code=422, detail="from must be on or before to")
    local_timezone = ZoneInfo(zone.farm.timezone)
    try:
        # Construct each local midnight separately: a DST day need not be 24 hours.
        first = datetime.combine(start, time.min, local_timezone)
        after_last = datetime.combine(end + timedelta(days=1), time.min, local_timezone)
        return first.astimezone(timezone.utc), after_last.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        raise HTTPException(status_code=422, detail="Date range is outside supported boundaries") from None


def one_decimal(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def daily_rollups(db: Session, zone_id: int, start: date, end: date) -> list[DailyRollup]:
    zone = get_zone(db, zone_id)
    first, after_last = utc_date_window(zone, start, end)
    devices = list(db.scalars(select(Device).where(Device.zone_id == zone_id).order_by(Device.id)))
    local_day = cast(func.timezone(zone.farm.timezone, Reading.ts), Date)
    value = cast(Reading.value, Numeric)
    # Aggregate per device/day in SQL instead of loading every measurement into Python.
    rows = db.execute(
        select(local_day.label("day"), Device.id, Device.type,
               func.count().label("reading_count"), func.sum(value).label("total"),
               func.min(value).label("minimum"))
        .select_from(Reading).join(Device, Reading.device_id == Device.id)
        .where(Device.zone_id == zone_id, Reading.ts >= first, Reading.ts < after_last)
        .group_by(local_day, Device.id, Device.type)
    )
    by_day = defaultdict(list)
    for row in rows:
        by_day[row.day].append(row)

    result = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        totals = by_day[day]
        moisture = [row for row in totals if row.type == "soil_moisture"]
        moisture_count = sum(row.reading_count for row in moisture)
        completeness = {device.id: 0.0 for device in devices}
        for row in totals:
            completeness[row.id] = one_decimal(Decimal(row.reading_count) / 96 * 100)
        result.append(DailyRollup(
            date=day,
            water_litres=sum((row.total for row in totals if row.type == "flow_meter"), Decimal(0)),
            avg_moisture=one_decimal(sum(row.total for row in moisture) / moisture_count) if moisture_count else None,
            min_moisture=one_decimal(min(row.minimum for row in moisture)) if moisture_count else None,
            completeness=completeness,
        ))
    return result


def irrigation_events(db: Session, zone_id: int, start: date, end: date) -> list[IrrigationEvent]:
    zone = get_zone(db, zone_id)
    first, after_last = utc_date_window(zone, start, end)
    readings = db.scalars(
        select(Reading).join(Device)
        .where(Device.zone_id == zone_id, Device.type == "flow_meter",
               Reading.ts >= first, Reading.ts < after_last)
        .order_by(Reading.device_id, Reading.ts, Reading.seq)
        .execution_options(yield_per=1000)
    )
    events = []
    current = None
    total = Decimal(0)
    for reading in readings:
        if current is not None and (
            reading.device_id != current.device_id or reading.value == 0
            or reading.ts - current.end > timedelta(minutes=15)
        ):
            current.total_litres = float(total)
            events.append(current)
            current = None
        if reading.value == 0:
            continue
        if current is None:
            current = IrrigationEvent(device_id=reading.device_id, start=reading.ts,
                                      end=reading.ts, readings=0, total_litres=0)
            total = Decimal(0)
        current.end = reading.ts.astimezone(timezone.utc)
        current.readings += 1
        total += Decimal(str(reading.value))
    if current is not None:
        current.total_litres = float(total)
        events.append(current)
    return sorted(events, key=lambda event: (event.start, event.device_id))
