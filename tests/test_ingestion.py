from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from random import Random

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.models import Device, Farm, Reading, Rejection, Zone
from app.services.seed import seed_database

pytestmark = pytest.mark.integration
HEADERS = {"X-Gateway-Key": "test-key"}


def row(**changes):
    return {"device_id": "FLOW", "seq": 1, "ts": "2026-11-10T00:00:00Z", "value": 12.5, **changes}


def post(client, rows):
    return client.post("/telemetry", headers=HEADERS, json={"readings": rows})


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def test_health_and_auth(client, sessions):
    assert client.get("/health").json() == {"status": "ok"}
    for headers in ({}, {"X-Gateway-Key": "wrong"}):
        response = client.post("/telemetry", headers=headers, json={"readings": [row()]})
        assert response.status_code == 401
        assert "detail" in response.json()
    with sessions() as db:
        assert count(db, Reading) == count(db, Rejection) == 0


def test_batch_limits_and_envelope(client, sessions):
    assert post(client, []).json() == {"accepted": 0, "duplicates": 0, "rejected": []}
    assert post(client, [row(seq=i) for i in range(501)]).status_code == 413
    with sessions() as db:
        assert count(db, Reading) == count(db, Rejection) == 0
    response = post(client, [row(seq=i) for i in range(500)])
    assert response.status_code == 200
    assert response.json()["accepted"] == 500
    for body in ({}, {"readings": {}}, {"readings": None}, []):
        assert client.post("/telemetry", headers=HEADERS, json=body).status_code == 422
    assert client.post("/telemetry", headers={**HEADERS, "Content-Type": "application/json"}, content="{").status_code == 422


def test_partial_batch_and_rejection_idempotency(client, sessions):
    rows = [row(), row(seq=2, ts="2026-11-10T05:45:00+05:30"),
            row(device_id="OTHER", ts="bad"), row(ts="bad"), row(value=-1),
            row(ts="2099-01-01T00:00:00Z", value=-1), row(seq="3"), None]
    expected = [{"index": i, "reason": reason} for i, reason in enumerate(
        ["unknown_device", "invalid_timestamp", "out_of_range", "future_timestamp", "invalid_sequence", "unknown_device"], start=2)]
    assert post(client, rows).json() == {"accepted": 2, "duplicates": 0, "rejected": expected}
    assert post(client, rows).json() == {"accepted": 0, "duplicates": 2, "rejected": expected}
    with sessions() as db:
        assert count(db, Reading) == 2
        assert count(db, Rejection) == 6
        assert db.scalar(select(Rejection).where(Rejection.reason == "out_of_range")).raw_payload == rows[4]
        assert db.get(Reading, ("FLOW", 2)).ts.isoformat() == "2026-11-10T00:15:00+00:00"


def test_duplicates_out_of_order_and_validation_before_duplicate(client, sessions):
    assert post(client, [row(seq=3), row(seq=1), row(seq=2), row(seq=1, value=99)]).json() == {
        "accepted": 3, "duplicates": 1, "rejected": [],
    }
    assert post(client, [row(seq=1, value=-1)]).json()["rejected"] == [{"index": 0, "reason": "out_of_range"}]
    with sessions() as db:
        assert db.get(Reading, ("FLOW", 1)).value == 12.5


def test_raw_json_preserved_for_unusual_payloads(client, sessions):
    invalid = {"device_id": "unknown\u0000", "seq": 1, "ts": "bad", "value": 1}
    response = post(client, [invalid, None, row()])
    assert response.status_code == 200
    assert response.json()["accepted"] == 1
    with sessions() as db:
        assert invalid in list(db.scalars(select(Rejection.raw_payload)))


def test_nonstandard_json_rejected(client):
    response = client.post("/telemetry", headers={**HEADERS, "Content-Type": "application/json"},
                           content='{"readings": [{"value": NaN}]}')
    assert response.status_code == 422


def test_simultaneous_overlapping_batches(client, sessions):
    barrier = Barrier(2)
    rows = [row(seq=i) for i in range(100)] + [row(value=-1)]

    def send(reverse):
        barrier.wait(timeout=10)
        response = post(client, list(reversed(rows)) if reverse else rows)
        assert response.status_code == 200
        return response.json()

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(send, [False, True]))
    assert sum(r["accepted"] for r in results) == 100
    assert sum(r["duplicates"] for r in results) == 100
    with sessions() as db:
        assert count(db, Reading) == 100
        assert count(db, Rejection) == 1


def test_database_constraints(sessions, seed_data):
    with sessions() as db:
        seed_database(db, seed_data)
    with sessions() as db:
        db.add(Reading(device_id="missing", seq=1, ts="2026-11-10T00:00:00Z", value=1))
        with pytest.raises(IntegrityError):
            db.commit()
    with sessions() as db:
        db.add(Device(id="INVALID", zone_id=db.scalar(select(Zone.id)), type="unsupported"))
        with pytest.raises(IntegrityError):
            db.commit()


def test_seed_repeat_and_conflict_rollback(sessions, seed_data):
    with sessions() as db:
        assert seed_database(db, seed_data) == {"farms": 2, "zones": 2, "devices": 3}
        assert seed_database(db, seed_data) == {"farms": 0, "zones": 0, "devices": 0}
        changed = seed_data.model_copy(deep=True)
        changed.farms[0].zones[0].devices.append(changed.farms[0].zones[0].devices[0].model_copy(update={"id": "NEW"}))
        changed.farms[1].timezone = "Asia/Kolkata"
        with pytest.raises(ValueError):
            seed_database(db, changed)
        assert count(db, Farm) == 2
        assert count(db, Zone) == 2
        assert count(db, Device) == 3
        assert db.get(Device, "NEW") is None


def test_failed_commit_rolls_back_entire_batch(client, sessions, monkeypatch):
    from sqlalchemy.orm import Session

    def fail_commit(self):
        raise RuntimeError("simulated commit failure")

    monkeypatch.setattr(Session, "commit", fail_commit)
    with pytest.raises(RuntimeError, match="simulated commit failure"):
        post(client, [row(), row(value=-1)])
    with sessions() as db:
        assert count(db, Reading) == count(db, Rejection) == 0


def test_six_overlapping_uploads(client, sessions):
    barrier = Barrier(6)

    def upload(number):
        rows = [row(seq=i) for i in range(number * 100, number * 100 + 499)]
        rows.append(row(seq=-1, value=-1))
        Random(number).shuffle(rows)
        barrier.wait(timeout=15)
        response = post(client, rows)
        assert response.status_code == 200
        result = response.json()
        assert result["accepted"] + result["duplicates"] == 499
        assert len(result["rejected"]) == 1
        return result

    with ThreadPoolExecutor(max_workers=6) as executor:
        results = list(executor.map(upload, range(6)))
    assert sum(result["accepted"] for result in results) == 999
    assert sum(result["duplicates"] for result in results) == 1995
    with sessions() as db:
        assert count(db, Reading) == 999
        assert count(db, Rejection) == 1


def test_rejection_write_failure_rolls_back_readings(client, sessions):
    with sessions.begin() as db:
        db.execute(text("ALTER TABLE rejections ADD CONSTRAINT test_reject_write CHECK (reason <> 'out_of_range')"))
    try:
        with pytest.raises(IntegrityError):
            post(client, [row(), row(seq=2, value=-1)])
        with sessions() as db:
            assert count(db, Reading) == count(db, Rejection) == 0
    finally:
        with sessions.begin() as db:
            db.execute(text("ALTER TABLE rejections DROP CONSTRAINT test_reject_write"))
    assert post(client, [row()]).json()["accepted"] == 1


def test_all_rejected_batch_and_reordered_payloads(client, sessions):
    invalid = row(value=-1)
    assert len(post(client, [invalid] * 500).json()["rejected"]) == 500
    reordered = dict(reversed(list(invalid.items())))
    assert post(client, [reordered]).json() == {
        "accepted": 0, "duplicates": 0, "rejected": [{"index": 0, "reason": "out_of_range"}],
    }
    with sessions() as db:
        assert count(db, Reading) == 0
        assert count(db, Rejection) == 1


def test_same_sequence_is_independent_per_device(client, sessions):
    result = post(client, [row(), row(device_id="MOIST")])
    assert result.json() == {"accepted": 2, "duplicates": 0, "rejected": []}
    with sessions() as db:
        assert count(db, Reading) == 2


@pytest.mark.parametrize("value", [-(2**63), 2**63 - 1])
def test_sequence_boundaries_roundtrip(client, value):
    assert post(client, [row(seq=value)]).json()["accepted"] == 1
    assert client.get("/devices/FLOW/readings").json()["items"][0]["seq"] == value


def test_invalid_utf8_body(client):
    response = client.post("/telemetry", headers={**HEADERS, "Content-Type": "application/json"}, content=b'\xff')
    assert response.status_code == 422
    assert "detail" in response.json()
