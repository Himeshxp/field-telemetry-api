import hashlib
import json
import math
from datetime import datetime, timedelta, timezone

from pydantic import AwareDatetime, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import Device, Reading, Rejection, Zone
from app.schemas.telemetry import RejectedReading, TelemetryResult

timestamp_adapter = TypeAdapter(AwareDatetime)


def validate_reading(raw: object, devices: dict[str, Device], now: datetime):
    """Return the first rejection reason, or normalized values ready for storage."""
    if not isinstance(raw, dict) or not isinstance(raw.get("device_id"), str):
        return "unknown_device", None
    device = devices.get(raw["device_id"])
    if device is None:
        return "unknown_device", None

    ts = raw.get("ts")
    # Reject epoch numbers/numeric strings: the contract requires ISO 8601 with a zone.
    if not isinstance(ts, str) or len(ts) < 11 or ts[10] not in "Tt ":
        return "invalid_timestamp", None
    try:
        timestamp = timestamp_adapter.validate_python(ts).astimezone(timezone.utc)
    except (ValidationError, ValueError, OverflowError):
        return "invalid_timestamp", None
    if timestamp > now + timedelta(minutes=5):
        return "future_timestamp", None

    value = raw.get("value")
    maximum = 2000 if device.type == "flow_meter" else 100
    if type(value) not in (int, float) or not 0 <= value <= maximum or not math.isfinite(value):
        return "out_of_range", None

    seq = raw.get("seq")
    # Extra structural rule, after the assignment's first four rules, before duplicate lookup.
    if type(seq) is not int or not -(2**63) <= seq < 2**63:
        return "invalid_sequence", None
    return None, {"device_id": device.id, "seq": seq, "ts": timestamp, "value": value}


def ingest(db: Session, farm_id: int, readings: list[object]) -> TelemetryResult:
    devices = {
        device.id: device
        for device in db.scalars(select(Device).join(Zone).where(Zone.farm_id == farm_id))
    }
    now = datetime.now(timezone.utc)
    result = TelemetryResult()
    valid = []
    rejected = []
    for index, raw in enumerate(readings):
        reason, normalized = validate_reading(raw, devices, now)
        if reason:
            result.rejected.append(RejectedReading(index=index, reason=reason))
            canonical = json.dumps([reason, raw], sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            rejected.append({
                "farm_id": farm_id, "raw_payload": raw, "reason": reason,
                "fingerprint": hashlib.sha256(canonical.encode()).hexdigest(),
            })
        else:
            valid.append(normalized)

    # Consistent lock ordering prevents opposing batches from deadlocking on unique keys.
    # ON CONFLICT handles both duplicates within a batch and simultaneous requests.
    if valid:
        statement = insert(Reading).values(sorted(valid, key=lambda r: (r["device_id"], r["seq"])))
        inserted = db.execute(statement.on_conflict_do_nothing(
            index_elements=[Reading.device_id, Reading.seq]
        ).returning(Reading.seq)).all()
        result.accepted = len(inserted)
        result.duplicates = len(valid) - len(inserted)
    if rejected:
        db.execute(insert(Rejection).values(sorted(rejected, key=lambda r: r["fingerprint"])).on_conflict_do_nothing(
            constraint="uq_rejections_farm_fingerprint"
        ))
    # Readings and rejection history commit together; never acknowledge an uncommitted batch.
    db.commit()
    return result
