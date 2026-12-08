import json
from unittest.mock import MagicMock

import httpx
import pytest

from scripts import replay, seed


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_seed_reads_utf8_with_or_without_bom(tmp_path, monkeypatch, capsys, seed_data, encoding):
    path = tmp_path / "seed.json"
    path.write_text(seed_data.model_dump_json(), encoding=encoding)
    monkeypatch.setattr("sys.argv", ["seed", str(path)])
    monkeypatch.setattr(seed, "SessionLocal", MagicMock())

    def save(db, data):
        assert data == seed_data
        return {"farms": 2, "zones": 2, "devices": 3}

    monkeypatch.setattr(seed, "seed_database", save)
    seed.main()
    assert "Created:" in capsys.readouterr().out


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_replay_reads_utf8_with_or_without_bom(tmp_path, monkeypatch, capsys, encoding):
    seed_path = tmp_path / "seed.json"
    data_path = tmp_path / "telemetry.jsonl"
    seed_path.write_text(json.dumps({"farms": [{"name": "Green Acres", "gateway_key": "test-key"}]}), encoding=encoding)
    row = {"device_id": "FLOW", "seq": 1, "ts": "2026-11-10T00:00:00Z", "value": 1}
    data_path.write_text(json.dumps(row) + "\n", encoding=encoding)
    monkeypatch.setattr("sys.argv", ["replay", "--seed", str(seed_path), "--data", str(data_path)])

    def respond(request):
        assert request.url.path == "/telemetry"
        assert request.headers["X-Gateway-Key"] == "test-key"
        assert json.loads(request.content) == {"readings": [row]}
        return httpx.Response(200, json={"accepted": 1, "duplicates": 0, "rejected": []})

    client = httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond))
    monkeypatch.setattr(replay.httpx, "Client", lambda **kwargs: client)
    replay.main()
    assert json.loads(capsys.readouterr().out) == {
        "accepted": 1, "duplicates": 0, "rejections_by_reason": {},
    }
