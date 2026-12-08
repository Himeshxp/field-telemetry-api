"""Replay the supplied JSONL through POST /telemetry in batches of 100."""
import argparse
import json
from collections import Counter
from pathlib import Path

import httpx


def replay(client, rows: list[object], gateway_key: str) -> dict:
    totals = {"accepted": 0, "duplicates": 0, "rejections_by_reason": Counter()}
    for offset in range(0, len(rows), 100):
        response = client.post("/telemetry", headers={"X-Gateway-Key": gateway_key},
                               json={"readings": rows[offset:offset + 100]})
        response.raise_for_status()
        result = response.json()
        totals["accepted"] += result["accepted"]
        totals["duplicates"] += result["duplicates"]
        totals["rejections_by_reason"].update(item["reason"] for item in result["rejected"])
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--data", type=Path, default=Path("data/telemetry.jsonl"))
    parser.add_argument("--seed", type=Path, default=Path("data/seed.json"))
    args = parser.parse_args()
    try:
        seed = json.loads(args.seed.read_text(encoding="utf-8-sig"))
        key = next(f["gateway_key"] for f in seed["farms"] if f["name"] == "Green Acres")
        rows = [json.loads(line) for line in args.data.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
        with httpx.Client(base_url=args.url, timeout=30) as client:
            totals = replay(client, rows, key)
    except (OSError, ValueError, KeyError, StopIteration, httpx.HTTPError):
        print("Replay failed. Check files, running API, and seed. Earlier successful batches may already be stored; retrying is safe.")
        raise SystemExit(1) from None
    print(json.dumps(totals, indent=2))


if __name__ == "__main__":
    main()
