import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.database import get_db
from app.main import app
from app.models import Farm, Reading, Rejection, Zone
from app.schemas.seed import SeedData
from app.services.seed import seed_database
from scripts.replay import replay


@pytest.mark.integration
def test_provided_dataset_replay(sessions):
    seed_path, data_path = Path("data/seed.json"), Path("data/telemetry.jsonl")
    if not seed_path.exists() or not data_path.exists():
        pytest.skip("Confidential assignment datasets are not present")
    data = SeedData.model_validate_json(seed_path.read_text(encoding="utf-8"))
    with sessions() as db:
        seed_database(db, data)
    key = next(f.gateway_key for f in data.farms if f.name == "Green Acres")
    rows = [json.loads(line) for line in data_path.read_text(encoding="utf-8").splitlines()]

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
    finally:
        app.dependency_overrides.clear()
