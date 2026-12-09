import json
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.database import get_db
from app.main import app
from app.models import Farm, Reading, Rejection, Zone
from app.schemas.seed import SeedData
from app.services.seed import seed_database
from scripts.replay import replay


def expected_readings(rows, farm):
    devices = {device.id: device.type for zone in farm.zones for device in zone.devices}
    result = {}
    for row in rows:
        if row["device_id"] not in devices:
            continue
        try:
            timestamp = datetime.fromisoformat(row["ts"])
        except ValueError:
            continue
        if timestamp.tzinfo is None or timestamp > datetime(2026, 12, 8, 0, 5, tzinfo=timezone.utc):
            continue
        maximum = 2000 if devices[row["device_id"]] == "flow_meter" else 100
        if 0 <= row["value"] <= maximum:
            result.setdefault((row["device_id"], row["seq"]), (timestamp, row["value"]))
    return result


def check_daily(actual, expected, farm, zone_name):
    devices = next(zone.devices for zone in farm.zones if zone.name == zone_name)
    local_timezone = ZoneInfo(farm.timezone)
    for day in actual:
        values = {device.id: [] for device in devices}
        for (device_id, _), (timestamp, value) in expected.items():
            if device_id in values and timestamp.astimezone(local_timezone).date() == date.fromisoformat(day["date"]):
                values[device_id].append(Decimal(str(value)))
        flow = [value for device in devices if device.type == "flow_meter" for value in values[device.id]]
        moisture = [value for device in devices if device.type == "soil_moisture" for value in values[device.id]]

        def rounded(value):
            return float(value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))

        assert day["water_litres"] == float(sum(flow))
        assert day["avg_moisture"] == (rounded(sum(moisture) / len(moisture)) if moisture else None)
        assert day["min_moisture"] == (rounded(min(moisture)) if moisture else None)
        assert day["completeness"] == {
            device.id: rounded(Decimal(len(values[device.id])) / 96 * 100) for device in devices
        }


def events_from_sql(db, zone_id):
    # An independent implementation: identify runs with lag() and a running group number.
    rows = db.execute(text("""
        WITH ordered AS (
            SELECT r.*, lag(ts) OVER w AS previous_ts, lag(value) OVER w AS previous_value
            FROM readings r JOIN devices d ON d.id = r.device_id
            WHERE d.zone_id = :zone AND d.type = 'flow_meter'
              AND ts >= '2026-11-09T18:30:00Z' AND ts < '2026-11-12T18:30:00Z'
            WINDOW w AS (PARTITION BY device_id ORDER BY ts, seq)
        ), grouped AS (
            SELECT *, sum(CASE WHEN value = 0 OR previous_value IS NULL OR previous_value = 0
                               OR ts - previous_ts > interval '15 minutes' THEN 1 ELSE 0 END)
                      OVER (PARTITION BY device_id ORDER BY ts, seq) AS run
            FROM ordered
        )
        SELECT device_id, min(ts) AS start, max(ts) AS end,
               count(*) AS readings, sum(value::numeric) AS total_litres
        FROM grouped WHERE value > 0 GROUP BY device_id, run ORDER BY start, device_id
    """), {"zone": zone_id}).mappings()
    return [{
        "device_id": row["device_id"],
        "start": row["start"].astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "end": row["end"].astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "readings": row["readings"], "total_litres": float(row["total_litres"]),
    } for row in rows]


@pytest.mark.integration
def test_provided_dataset_replay(sessions):
    seed_path, data_path = Path("data/seed.json"), Path("data/telemetry.jsonl")
    if not seed_path.exists() or not data_path.exists():
        pytest.skip("Confidential assignment datasets are not present")
    data = SeedData.model_validate_json(seed_path.read_text(encoding="utf-8-sig"))
    with sessions() as db:
        seed_database(db, data)
    key = next(f.gateway_key for f in data.farms if f.name == "Green Acres")
    rows = [json.loads(line) for line in data_path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    farm = next(farm for farm in data.farms if farm.name == "Green Acres")
    expected = expected_readings(rows, farm)

    def override_db():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    try:
        # Freeze only the ingestion clock so this regression remains stable after March 2027.
        # The replay CLI continues to use actual server time.
        with patch("app.services.telemetry.datetime") as clock, TestClient(app) as client:
            clock.now.return_value = datetime(2026, 12, 8, tzinfo=timezone.utc)
            first = replay(client, rows, key)
            second = replay(client, rows, key)
            report = {"gaps": {}, "zones": {}}
            for device_id in ("GA-Z1-FLOW", "GA-Z1-MOIST", "GA-Z2-FLOW", "GA-Z2-MOIST"):
                response = client.get(f"/devices/{device_id}/gaps")
                assert response.status_code == 200
                report["gaps"][device_id] = response.json()
            with sessions() as db:
                zones = db.execute(select(Zone.id, Zone.name).join(Farm).where(Farm.name == "Green Acres")).all()
            for zone_id, name in zones:
                params = {"from": "2026-11-10", "to": "2026-11-12"}
                daily = client.get(f"/zones/{zone_id}/daily", params=params)
                events = client.get(f"/zones/{zone_id}/irrigation-events", params=params)
                assert daily.status_code == events.status_code == 200
                report["zones"][name] = {"daily": daily.json(), "events": events.json()}
                check_daily(daily.json(), expected, farm, name)
                with sessions() as db:
                    assert events.json() == events_from_sql(db, zone_id)
                assert sum(day["water_litres"] for day in daily.json()) == pytest.approx(
                    sum(event["total_litres"] for event in events.json())
                )
            print("Dataset analytics:", json.dumps(report, indent=2))
            assert report["gaps"] == {
                "GA-Z1-FLOW": [], "GA-Z1-MOIST": [], "GA-Z2-FLOW": [],
                "GA-Z2-MOIST": [{"from": "2026-11-11T07:15:00Z", "to": "2026-11-11T09:30:00Z", "missing_readings": 8}],
            }
            assert [day["water_litres"] for day in report["zones"]["Zone 1"]["daily"]] == [2758.0, 2677.1, 2209.7]
            assert [day["water_litres"] for day in report["zones"]["Zone 2"]["daily"]] == [3605.0, 5404.5, 3600.4]
            assert len(report["zones"]["Zone 1"]["events"]) == 7
            assert len(report["zones"]["Zone 2"]["events"]) == 4
        print("Dataset first replay:", first)
        print("Dataset second replay:", second)
        assert len(rows) == 1150
        assert first == {"accepted": 1141, "duplicates": 3, "rejections_by_reason": {
            "unknown_device": 2, "invalid_timestamp": 1, "out_of_range": 2, "future_timestamp": 1,
        }}
        assert second == {"accepted": 0, "duplicates": 1144, "rejections_by_reason": first["rejections_by_reason"]}
        with sessions() as db:
            assert db.scalar(select(func.count()).select_from(Reading)) == 1141
            assert db.scalar(select(func.count()).select_from(Rejection)) == 6
            stored = {(row.device_id, row.seq): (row.ts, row.value) for row in db.scalars(select(Reading))}
            assert stored == expected
    finally:
        app.dependency_overrides.clear()
