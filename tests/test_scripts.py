import json
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from scripts import replay, seed


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_seed_encoding(tmp_path, monkeypatch, seed_data, encoding):
    path = tmp_path / "seed.json"
    path.write_text(seed_data.model_dump_json(), encoding=encoding)
    monkeypatch.setattr("sys.argv", ["seed", str(path)])
    monkeypatch.setattr(seed, "SessionLocal", nullcontext)
    save = Mock(return_value={"farms": 2, "zones": 2, "devices": 3})
    monkeypatch.setattr(seed, "seed_database", save)
    seed.main()
    save.assert_called_once_with(None, seed_data)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_replay_encoding(tmp_path, monkeypatch, encoding):
    seed_path = tmp_path / "seed.json"
    data_path = tmp_path / "telemetry.jsonl"
    seed_path.write_text(json.dumps({"farms": [{"name": "Green Acres", "gateway_key": "test-key"}]}), encoding=encoding)
    row = {"device_id": "FLOW", "seq": 1, "ts": "2026-11-10T00:00:00Z", "value": 1}
    data_path.write_text(json.dumps(row) + "\n", encoding=encoding)
    monkeypatch.setattr("sys.argv", ["replay", "--seed", str(seed_path), "--data", str(data_path)])

    monkeypatch.setattr(replay.httpx, "Client", lambda **kwargs: nullcontext())
    send = Mock(return_value={"accepted": 1, "duplicates": 0, "rejections_by_reason": {}})
    monkeypatch.setattr(replay, "replay", send)
    replay.main()
    send.assert_called_once_with(None, [row], "test-key")
