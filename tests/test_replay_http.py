import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select, text

from app.models import Farm

pytestmark = pytest.mark.integration


def test_seed_and_replay_over_http(sessions, pg_engine, seed_data, tmp_path):
    seed_data.farms[0].name = "Green Acres"
    seed_path = tmp_path / "seed.json"
    data_path = tmp_path / "telemetry.jsonl"
    seed_path.write_text(seed_data.model_dump_json(), encoding="utf-8-sig")
    beginning = datetime(2000, 1, 1, tzinfo=timezone.utc)
    rows = [{"device_id": "FLOW", "seq": i + 1,
             "ts": (beginning + timedelta(minutes=15 * i)).isoformat(), "value": 1}
            for i in range(205)]
    rows += rows[:3]
    rows += [dict(rows[0], device_id="missing"), dict(rows[0], value=-1), dict(rows[0], ts="bad")]
    data_path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8-sig")

    with pg_engine.connect() as db:
        schema = db.scalar(text("SELECT current_schema()"))
    assert schema.startswith("test_telemetry_")
    env = os.environ.copy()
    # Explicit connection options keep both child processes inside the test schema.
    env["DATABASE_URL"] = pg_engine.url.update_query_dict({
        "options": f"-csearch_path={schema}", "connect_timeout": "5",
    }).render_as_string(hide_password=False)
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    seed = subprocess.run([sys.executable, "-m", "scripts.seed", str(seed_path)],
                          env=env, capture_output=True, text=True, timeout=30, creationflags=flags)
    assert seed.returncode == 0, seed.stdout

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags,
    )
    try:
        with httpx.Client(base_url=url, timeout=10) as client:
            deadline = time.monotonic() + 20
            while True:
                assert server.poll() is None, "Test API exited during startup"
                try:
                    assert client.get("/health").status_code == 200
                    break
                except httpx.ConnectError:
                    assert time.monotonic() < deadline, "Test API startup timed out"
                    time.sleep(0.1)

            for accepted, duplicates in [(205, 3), (0, 208)]:
                replay = subprocess.run(
                    [sys.executable, "-m", "scripts.replay", "--url", url,
                     "--seed", str(seed_path), "--data", str(data_path)],
                    env=env, capture_output=True, text=True, timeout=60, creationflags=flags,
                )
                assert replay.returncode == 0, replay.stdout
                assert json.loads(replay.stdout) == {
                    "accepted": accepted, "duplicates": duplicates,
                    "rejections_by_reason": {"unknown_device": 1, "out_of_range": 1, "invalid_timestamp": 1},
                }

            params = {"limit": 37}
            received = []
            while True:
                response = client.get("/devices/FLOW/readings", params=params)
                assert response.status_code == 200
                page = response.json()
                received.extend(page["items"])
                if page["next_cursor"] is None:
                    break
                params["cursor"] = page["next_cursor"]
            assert [row["seq"] for row in received] == list(range(1, 206))
            with sessions() as db:
                farm_id = db.scalar(select(Farm.id).where(Farm.name == "Green Acres"))
            rejections = client.get(f"/farms/{farm_id}/rejections")
            assert rejections.status_code == 200
            assert len(rejections.json()["items"]) == 3
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=10)
