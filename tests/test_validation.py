from datetime import datetime, timedelta, timezone

import pytest

from app.models import Device
from app.services.telemetry import validate_reading

NOW = datetime(2026, 12, 8, tzinfo=timezone.utc)
DEVICES = {"FLOW": Device(id="FLOW", type="flow_meter"), "MOIST": Device(id="MOIST", type="soil_moisture")}


def row(**changes):
    return {"device_id": "FLOW", "seq": 1, "ts": "2026-11-10T00:00:00Z", "value": 12.5, **changes}


@pytest.mark.parametrize("raw,reason", [
    (None, "unknown_device"), (42, "unknown_device"), ([], "unknown_device"),
    (row(device_id=["FLOW"]), "unknown_device"),
    (row(device_id="OTHER", ts="bad", value=-1), "unknown_device"),
    (row(ts="bad", value=-1), "invalid_timestamp"),
    (row(ts="2026-11-10T00:00:00"), "invalid_timestamp"),
    (row(ts=1794268800), "invalid_timestamp"),
    (row(ts="1794268800"), "invalid_timestamp"),
    (row(ts="2026-11-10"), "invalid_timestamp"),
    (row(ts=(NOW + timedelta(minutes=5, microseconds=1)).isoformat(), value=-1), "future_timestamp"),
    (row(value=-1), "out_of_range"), (row(value=2000.1), "out_of_range"),
    (row(value=True), "out_of_range"), (row(value="12"), "out_of_range"),
    (row(value=None), "out_of_range"), (row(value=float("nan")), "out_of_range"),
    (row(value=float("inf")), "out_of_range"), (row(value=10**400), "out_of_range"),
    (row(device_id="MOIST", value=100.1), "out_of_range"),
    (row(seq=True), "invalid_sequence"), (row(seq=1.0), "invalid_sequence"),
    (row(seq="1"), "invalid_sequence"), (row(seq=None), "invalid_sequence"),
    (row(seq=2**63), "invalid_sequence"),
])
def test_first_failure(raw, reason):
    assert validate_reading(raw, DEVICES, NOW) == (reason, None)


@pytest.mark.parametrize("device,value", [("FLOW", 0), ("FLOW", 2000), ("MOIST", 0), ("MOIST", 100)])
def test_inclusive_ranges(device, value):
    reason, normalized = validate_reading(row(device_id=device, value=value), DEVICES, NOW)
    assert reason is None
    assert normalized["value"] == value


def test_timestamp_normalization_and_future_boundary():
    reason, normalized = validate_reading(row(ts="2026-11-10T05:30:00+05:30"), DEVICES, NOW)
    assert reason is None
    assert normalized["ts"] == datetime(2026, 11, 10, tzinfo=timezone.utc)
    assert validate_reading(row(ts=(NOW + timedelta(minutes=5)).isoformat()), DEVICES, NOW)[0] is None
