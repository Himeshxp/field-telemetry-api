import base64
import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, text

from app.models import Device, Farm, Reading, Zone
from app.services.analytics import irrigation_events
from app.services.readings import find_gaps, list_readings

pytestmark = pytest.mark.integration


def add_readings(sessions, entries):
    with sessions.begin() as db:
        db.add_all(Reading(device_id=device, seq=seq, ts=datetime.fromisoformat(ts), value=value)
                   for device, seq, ts, value in entries)


def zone_id(sessions):
    with sessions() as db:
        return db.scalar(select(Device.zone_id).where(Device.id == "FLOW"))


def farm_id(sessions, name="Test Farm"):
    with sessions() as db:
        return db.scalar(select(Farm.id).where(Farm.name == name))


def test_readings_order_filters_and_cursor(client, sessions):
    add_readings(sessions, [
        ("FLOW", 4, "2026-11-10T00:30:00+00:00", 4),
        ("FLOW", 2, "2026-11-10T00:00:00+00:00", 2),
        ("FLOW", 1, "2026-11-10T00:00:00+00:00", 1),
        ("FLOW", 3, "2026-11-10T00:15:00+00:00", 3),
        ("MOIST", 1, "2026-11-10T00:00:00+00:00", 50),
    ])
    filters = {"from": "2026-11-10T05:30:00+05:30", "to": "2026-11-10T06:00:00+05:30", "limit": 1}
    found = []
    while True:
        response = client.get("/devices/FLOW/readings", params=filters)
        assert response.status_code == 200
        page = response.json()
        found.extend(page["items"])
        if page["next_cursor"] is None:
            break
        filters["cursor"] = page["next_cursor"]
    assert [row["seq"] for row in found] == [1, 2, 3]
    assert all(row["ts"].endswith("Z") for row in found)
    assert len(client.get("/devices/FLOW/readings").json()["items"]) == 4


def test_cursor_validated_and_bound_to_query(client, sessions):
    add_readings(sessions, [("FLOW", i, "2026-11-10T00:00:00+00:00", 1) for i in (1, 2)])
    cursor = client.get("/devices/FLOW/readings", params={"limit": 1}).json()["next_cursor"]
    assert client.get("/devices/MOIST/readings", params={"cursor": cursor}).status_code == 422
    assert client.get("/devices/FLOW/readings", params={"cursor": cursor, "from": "2026-11-10T00:00:00Z"}).status_code == 422
    for invalid in ("%%%", "", "☃", base64.urlsafe_b64encode(b'{}').decode()):
        assert client.get("/devices/FLOW/readings", params={"cursor": invalid}).status_code == 422
    payload = json.loads(base64.urlsafe_b64decode(cursor))
    payload["seq"] = 2**100
    bad_cursor = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
    assert client.get("/devices/FLOW/readings", params={"cursor": bad_cursor}).status_code == 422


def test_cursor_timestamp_outside_utc_range(client):
    payload = {"device_id": "FLOW", "start": None, "end": None,
               "ts": "0001-01-01T00:00:00+01:00", "seq": 1}
    cursor = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
    assert client.get("/devices/FLOW/readings", params={"cursor": cursor}).status_code == 422


def test_pagination_stays_after_last_key_when_late_data_arrives(client, sessions):
    add_readings(sessions, [("FLOW", i, f"2026-11-10T00:{minute}:00+00:00", 1)
                            for i, minute in [(2, "15"), (4, "45")]])
    cursor = client.get("/devices/FLOW/readings", params={"limit": 1}).json()["next_cursor"]
    add_readings(sessions, [("FLOW", 1, "2026-11-10T00:00:00+00:00", 1),
                            ("FLOW", 3, "2026-11-10T00:30:00+00:00", 1)])
    page = client.get("/devices/FLOW/readings", params={"cursor": cursor}).json()
    assert [row["seq"] for row in page["items"]] == [3, 4]


@pytest.mark.parametrize("params", [
    {"limit": 0}, {"limit": 501}, {"limit": "bad"},
    {"from": "2026-11-10T00:00:00"}, {"to": "bad"},
    {"from": "2026-11-11T00:00:00Z", "to": "2026-11-10T00:00:00Z"},
    {"from": "2026-11-10T00:00:00Z", "to": "2026-11-10T00:00:00Z"},
])
def test_invalid_reading_queries(client, params):
    assert client.get("/devices/FLOW/readings", params=params).status_code == 422


def test_gaps_strict_threshold_and_sorted_times(client, sessions):
    assert client.get("/devices/FLOW/gaps").json() == []
    add_readings(sessions, [
        ("FLOW", 4, "2026-11-10T01:30:00+00:00", 1),
        ("FLOW", 1, "2026-11-10T00:00:00+00:00", 1),
        ("FLOW", 2, "2026-11-10T00:15:00+00:00", 1),
        ("FLOW", 3, "2026-11-10T00:45:00+00:00", 1),
        ("FLOW", 5, "2026-11-10T01:30:00+00:00", 1),
        ("FLOW", 6, "2026-11-10T02:01:00+00:00", 1),
    ])
    assert client.get("/devices/FLOW/gaps").json() == [
        {"from": "2026-11-10T00:45:00Z", "to": "2026-11-10T01:30:00Z", "missing_readings": 2},
        {"from": "2026-11-10T01:30:00Z", "to": "2026-11-10T02:01:00Z", "missing_readings": 1},
    ]


def test_daily_local_midnight_empty_days_and_decimal_rounding(client, sessions):
    add_readings(sessions, [
        ("FLOW", 1, "2026-11-09T18:29:59+00:00", 999),  # Before local Nov 10.
        ("FLOW", 2, "2026-11-09T18:30:00+00:00", 0.1),
        ("FLOW", 3, "2026-11-10T18:29:59+00:00", 0.2),
        ("FLOW", 4, "2026-11-10T18:30:00+00:00", 40),  # Local Nov 11.
        ("MOIST", 1, "2026-11-09T18:30:00+00:00", 20.1),
        ("MOIST", 2, "2026-11-10T00:00:00+00:00", 20.2),
        ("OTHER", 1, "2026-11-10T00:00:00+00:00", 1000),
    ])
    response = client.get(f"/zones/{zone_id(sessions)}/daily", params={"from": "2026-11-10", "to": "2026-11-12"})
    assert response.status_code == 200
    assert response.json() == [
        {"date": "2026-11-10", "water_litres": 0.3, "avg_moisture": 20.2, "min_moisture": 20.1,
         "completeness": {"FLOW": 2.1, "MOIST": 2.1}},
        {"date": "2026-11-11", "water_litres": 40, "avg_moisture": None, "min_moisture": None,
         "completeness": {"FLOW": 1.0, "MOIST": 0.0}},
        {"date": "2026-11-12", "water_litres": 0, "avg_moisture": None, "min_moisture": None,
         "completeness": {"FLOW": 0.0, "MOIST": 0.0}},
    ]


@pytest.mark.parametrize("day,start,hours", [
    ("2026-03-08", "2026-03-08T05:00:00+00:00", 23),
    ("2026-11-01", "2026-11-01T04:00:00+00:00", 25),
])
def test_daily_dst_boundaries_keep_assignment_denominator(client, sessions, day, start, hours):
    with sessions.begin() as db:
        farm = db.scalar(select(Farm).where(Farm.name == "Test Farm"))
        farm.timezone = "America/New_York"
    beginning = datetime.fromisoformat(start)
    add_readings(sessions, [("FLOW", i, (beginning + timedelta(minutes=15 * i)).isoformat(), 1)
                            for i in range(hours * 4 + 1)])
    result = client.get(f"/zones/{zone_id(sessions)}/daily", params={"from": day, "to": day}).json()[0]
    assert result["water_litres"] == hours * 4
    assert result["completeness"]["FLOW"] == (95.8 if hours == 23 else 104.2)


def test_events_zero_gap_single_reading_and_midnight(client, sessions):
    add_readings(sessions, [
        ("FLOW", 1, "2026-11-10T18:00:00+00:00", 0),
        ("FLOW", 2, "2026-11-10T18:15:00+00:00", 0.1),
        ("FLOW", 3, "2026-11-10T18:30:00+00:00", 0.2),
        ("FLOW", 4, "2026-11-10T18:45:00+00:00", 0),
        ("FLOW", 5, "2026-11-10T19:00:00+00:00", 10),
        ("FLOW", 6, "2026-11-10T19:15:01+00:00", 20),
        ("MOIST", 1, "2026-11-10T18:20:00+00:00", 50),
    ])
    url = f"/zones/{zone_id(sessions)}/irrigation-events"
    result = client.get(url, params={"from": "2026-11-10", "to": "2026-11-11"}).json()
    assert result == [
        {"device_id": "FLOW", "start": "2026-11-10T18:15:00Z", "end": "2026-11-10T18:30:00Z", "readings": 2, "total_litres": 0.3},
        {"device_id": "FLOW", "start": "2026-11-10T19:00:00Z", "end": "2026-11-10T19:00:00Z", "readings": 1, "total_litres": 10},
        {"device_id": "FLOW", "start": "2026-11-10T19:15:01Z", "end": "2026-11-10T19:15:01Z", "readings": 1, "total_litres": 20},
    ]
    # A requested date boundary clips the run; midnight inside a range does not split it.
    clipped = client.get(url, params={"from": "2026-11-11", "to": "2026-11-11"}).json()
    assert clipped[0]["start"] == "2026-11-10T18:30:00Z"
    assert clipped[0]["total_litres"] == 0.2


def test_multiple_devices_do_not_merge_events_and_moisture_is_weighted(client, sessions):
    zid = zone_id(sessions)
    with sessions.begin() as db:
        db.add_all([Device(id="FLOW2", zone_id=zid, type="flow_meter"),
                    Device(id="MOIST2", zone_id=zid, type="soil_moisture")])
    add_readings(sessions, [
        ("FLOW", 1, "2026-11-10T00:00:00+00:00", 10),
        ("FLOW2", 1, "2026-11-10T00:00:00+00:00", 20),
        ("FLOW2", 2, "2026-11-10T00:15:00+00:00", 20),
        ("MOIST", 1, "2026-11-10T00:00:00+00:00", 10),
        ("MOIST2", 1, "2026-11-10T00:00:00+00:00", 40),
        ("MOIST2", 2, "2026-11-10T00:15:00+00:00", 40),
    ])
    params = {"from": "2026-11-10", "to": "2026-11-10"}
    events = client.get(f"/zones/{zid}/irrigation-events", params=params).json()
    assert [(event["device_id"], event["total_litres"]) for event in events] == [("FLOW", 10), ("FLOW2", 40)]
    day = client.get(f"/zones/{zid}/daily", params=params).json()[0]
    assert day["water_litres"] == 50
    assert day["avg_moisture"] == 30
    assert day["min_moisture"] == 10


def test_empty_entities_and_no_moisture_sensor(client, sessions):
    assert client.get("/devices/FLOW/readings").json() == {"items": [], "next_cursor": None}
    params = {"from": "2026-11-10", "to": "2026-11-10"}
    with sessions.begin() as db:
        other_zone = db.scalar(select(Device.zone_id).where(Device.id == "OTHER"))
        empty_zone = Zone(farm_id=farm_id(sessions), name="Empty", area_hectares=1)
        db.add(empty_zone)
        db.flush()
        empty_id = empty_zone.id
    for zid in (zone_id(sessions), other_zone, empty_id):
        assert client.get(f"/zones/{zid}/irrigation-events", params=params).json() == []
        day = client.get(f"/zones/{zid}/daily", params=params).json()[0]
        assert day["avg_moisture"] is None and day["water_litres"] == 0
    assert client.get(f"/zones/{empty_id}/daily", params=params).json()[0]["completeness"] == {}


@pytest.mark.parametrize("endpoint", ["daily", "irrigation-events"])
@pytest.mark.parametrize("params", [
    {}, {"from": "bad", "to": "2026-11-10"},
    {"from": "2026-11-11", "to": "2026-11-10"},
    {"from": "9999-12-31", "to": "9999-12-31"},
])
def test_invalid_date_ranges(client, sessions, endpoint, params):
    response = client.get(f"/zones/{zone_id(sessions)}/{endpoint}", params=params)
    assert response.status_code == 422
    assert "detail" in response.json()


@pytest.mark.parametrize("url", [
    "/devices/missing/readings", "/devices/missing/gaps", "/farms/999999/rejections",
    "/zones/999999/daily?from=2026-11-10&to=2026-11-10",
    "/zones/999999/irrigation-events?from=2026-11-10&to=2026-11-10",
])
def test_missing_entities_return_404(client, url):
    response = client.get(url)
    assert response.status_code == 404
    assert "detail" in response.json()


def test_rejections_filter_pagination_and_farm_isolation(client, sessions):
    own_id, other_id = farm_id(sessions), farm_id(sessions, "Other Farm")
    rows = [{"device_id": "missing"}, None, {"device_id": "FLOW", "seq": 1, "ts": "bad", "value": 1}]
    assert client.post("/telemetry", headers={"X-Gateway-Key": "test-key"}, json={"readings": rows}).status_code == 200
    assert client.post("/telemetry", headers={"X-Gateway-Key": "other-key"}, json={"readings": [None]}).status_code == 200
    url = f"/farms/{own_id}/rejections"
    first = client.get(url, params={"limit": 1, "reason": "unknown_device"}).json()
    second = client.get(url, params={"limit": 1, "reason": "unknown_device", "after_id": first["next_after_id"]}).json()
    assert len(first["items"]) == len(second["items"]) == 1
    assert second["next_after_id"] is None
    items = first["items"] + second["items"]
    assert all(item["farm_id"] == own_id and item["reason"] == "unknown_device" for item in items)
    assert all(item["received_at"].endswith("Z") for item in items)
    assert all("fingerprint" not in item and "gateway_key" not in item for item in items)
    assert {json.dumps(item["raw_payload"], sort_keys=True) for item in items} == {"null", '{"device_id": "missing"}'}
    assert len(client.get(f"/farms/{other_id}/rejections").json()["items"]) == 1
    assert client.get(url, params={"reason": "not_a_reason"}).json() == {"items": [], "next_after_id": None}
    for params in ({"limit": 0}, {"limit": 501}, {"after_id": -1}, {"after_id": 2**63}, {"reason": ""}):
        assert client.get(url, params=params).status_code == 422


def test_response_timestamps_are_utc_even_with_non_utc_database_session(client, sessions):
    from datetime import date, timezone

    add_readings(sessions, [
        ("FLOW", 1, "2026-11-10T00:00:00+00:00", 1),
        ("FLOW", 2, "2026-11-10T00:15:00+00:00", 1),
        ("FLOW", 3, "2026-11-10T01:00:00+00:00", 1),
    ])
    zid = zone_id(sessions)
    with sessions() as db:
        db.execute(text("SET LOCAL TIME ZONE 'Asia/Kolkata'"))
        page = list_readings(db, "FLOW", None, None, 100, None)
        gaps = find_gaps(db, "FLOW")
        events = irrigation_events(db, zid, date(2026, 11, 10), date(2026, 11, 10))
        timestamps = [item.ts for item in page.items]
        timestamps += [value for gap in gaps for value in (gap.start, gap.end)]
        timestamps += [value for event in events for value in (event.start, event.end)]
        assert all(value.tzinfo == timezone.utc for value in timestamps)
