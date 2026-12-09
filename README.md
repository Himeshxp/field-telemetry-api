# Field Telemetry API

A FastAPI and PostgreSQL service for ingesting irrigation sensor readings, recording
rejections, and retrieving daily summaries, irrigation events, and missing-data periods.

## Setup and execution

Requirements: Python 3.11 or later, Docker, and Docker Compose.
Place the supplied files at `data/seed.json` and `data/telemetry.jsonl`.

The following commands use PowerShell from the repository root:

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
```

Configure the following variables in a local `.env` file, replacing the placeholders:

```dotenv
POSTGRES_PASSWORD=<database-password>
DATABASE_URL=postgresql+psycopg://postgres:<url-encoded-password>@localhost:5433/telemetry
```

Start the database, apply migrations, load the seed data, and start the API:

```powershell
docker compose up -d db
$env:PGCONNECT_TIMEOUT = '5'
.venv/Scripts/python.exe -m alembic upgrade head
.venv/Scripts/python.exe -m scripts.seed
.venv/Scripts/python.exe -m uvicorn app.main:app --reload
```

The current Compose configuration starts PostgreSQL only; the API runs locally.
Combined API and database startup through Compose is not yet implemented.

API documentation is available at <http://127.0.0.1:8000/docs>.
Use `X-Gateway-Key` with a key from the seed file when calling `POST /telemetry`.
The health endpoint is `GET /health`.

### Dataset replay

With the API running, execute in another terminal:

```powershell
.venv/Scripts/python.exe -m scripts.replay
```

The script posts batches of 100 using Green Acres' gateway key from the seed file.
Optional arguments are `--url`, `--data`, and `--seed`.

### Tests

```powershell
.venv/Scripts/python.exe -m pytest -q
```

Tests require PostgreSQL and a database user with permission to create schemas. They
create and remove an isolated test schema without modifying application records.
The supplied-dataset test is skipped if the input files are absent.

The latest full test run passed 92 tests, with one Starlette/httpx deprecation warning.
Coverage includes simultaneous overlapping uploads, database rollback, pagination,
timezone boundaries, and malformed requests. An end-to-end test starts a temporary
HTTP server and executes the seed and replay commands against the isolated schema.

The dataset checks compare every stored reading with the input, calculate daily results
independently in Python, and verify irrigation events using SQL window functions.

## Schema, constraints, and indexes

| Table | Purpose and constraints |
|---|---|
| `farms` | Farm name, IANA timezone, and gateway key. Names and gateway keys are unique. |
| `zones` | Farm foreign key, name, and finite positive area. Names are unique within a farm. |
| `devices` | String primary key, zone foreign key, and checked `flow_meter` or `soil_moisture` type. |
| `readings` | Device foreign key, sequence, timestamp, and value. Composite primary key `(device_id, seq)` prevents duplicates. |
| `rejections` | Farm foreign key, first receipt time, raw JSON, rejection reason, and fingerprint. `(farm_id, fingerprint)` prevents repeated audit records. |

Readings use `timestamptz` and are normalized to UTC. Database constraints enforce values
between 0 and 2000; the ingestion service applies the moisture-specific maximum of 100.
Seed validation checks IANA timezones before writing.

Foreign-key indexes support farm/device lookups. The `(device_id, ts, seq)` index supports
ordered retrieval and cursor pagination. Rejection indexes support farm/time and
farm/reason queries. Raw rejection payloads use JSON rather than JSONB to preserve
escaped null characters in invalid readings; payload contents are not indexed.

Alembic manages schema changes. Seeding is transactional and repeatable; conflicting
existing configuration causes a rollback rather than silently changing records.

## Implementation and assumptions

- Ingestion validates ownership, timestamp format, future timestamps, and value range
  before duplicate handling. Invalid rows do not prevent valid rows from being accepted.
  Out-of-order readings are allowed. Batches exceeding 500 readings return 413.
- Missing, boolean, non-integer, or out-of-range sequence numbers produce
  `invalid_sequence` after the specified validation rules. Sequences use signed 64-bit
  integers. Nonstandard JSON numbers such as NaN and Infinity return 422.
- PostgreSQL `ON CONFLICT DO NOTHING ... RETURNING` handles concurrent duplicates.
  Existing readings are never overwritten. Readings and rejections commit together.
- Repeated identical rejected payloads share one audit record per farm and reason,
  implementing the requirement that replaying a batch stores nothing new. Each rejected
  occurrence is still included in the response. Payloads are preserved semantically,
  not as the original request bytes.
- Reading filters use `from <= ts < to`. Cursor pagination orders by `(ts, seq)` and
  requires the same device and filters on subsequent pages. It is not a snapshot;
  late readings inserted before the cursor require restarting pagination.
- Daily and event date ranges include both specified dates in the farm's local timezone.
  Local date boundaries are converted separately to UTC to account for daylight saving.
- Daily aggregation runs in SQL to reduce data transfer. Decimal arithmetic and half-up
  rounding produce one-decimal moisture and completeness results. Empty days have zero
  water, null moisture, and zero completeness. Multiple moisture sensors contribute a
  reading-weighted average.
- Completeness follows `count / 96 * 100` without capping, including on daylight-saving
  days or when different sequences share a timestamp.
- Gaps and events use Python loops over ordered query results to keep the time-series
  rules explicit. Gaps require a separation greater than 30 minutes. Missing samples
  are `floor(elapsed / 15 minutes) - 1`; partial trailing intervals are ignored.
  Missing periods outside the observed reading history are not inferred.
- Events end on zero flow or a separation greater than 15 minutes and are calculated
  separately for each flow meter. Events crossing the requested date boundaries are
  clipped to the range. Midnight within the range does not split an event.
- Response timestamp fields use UTC. Rejection payloads retain their original timestamp
  strings. Rejection history supports reason filtering and ascending-ID pagination.
- Gateway authentication applies to ingestion, as specified. GET endpoints do not require
  authentication. Gateway keys are stored in plaintext; hashing is not implemented.

## Dataset results

Results were verified against PostgreSQL through the API using the supplied 1,150-row
file. The ingestion reference time is December 8, 2026; the regression test fixes that
clock to make the results reproducible. The replay CLI uses actual server time.

### Ingestion

| Result | First replay | Second replay |
|---|---:|---:|
| Accepted | 1,141 | 0 |
| Duplicates | 3 | 1,144 |
| unknown_device | 2 | 2 |
| invalid_timestamp | 1 | 1 |
| future_timestamp | 1 | 1 |
| out_of_range | 2 | 2 |


After both replays, storage contained 1,141 readings and six rejection records.
One source timestamp is March 1, 2027; its future-timestamp classification changes as
server time advances. Replaying into an already-populated database changes the
accepted/duplicate counts.

### Daily summaries, gaps, and irrigation events

The reporting range is November 10-12, 2026, in the farms' local timezone.

| Zone | Local day | Water (litres) | Avg moisture | Min moisture | Flow completeness | Moisture completeness |
|---|---|---:|---:|---:|---:|---:|
| Zone 1 | 2026-11-10 | 2758.0 | 34.5 | 26.1 | 100.0% | 99.0% |
| Zone 1 | 2026-11-11 | 2677.1 | 45.3 | 36.6 | 100.0% | 100.0% |
| Zone 1 | 2026-11-12 | 2209.7 | 55.6 | 47.2 | 99.0% | 100.0% |
| Zone 2 | 2026-11-10 | 3605.0 | 37.7 | 25.9 | 100.0% | 100.0% |
| Zone 2 | 2026-11-11 | 5404.5 | 50.9 | 36.4 | 99.0% | 91.7% |
| Zone 2 | 2026-11-12 | 3600.4 | 57.3 | 54.6 | 100.0% | 100.0% |

**Gaps:** `GA-Z2-MOIST` has one: `2026-11-11T07:15:00Z` to
`2026-11-11T09:30:00Z`, with **8 missing readings**. The other three Green Acres devices
have no gap strictly greater than 30 minutes. This does not imply 100% completeness:
one missing sample produces a 30-minute separation, which the gap rule excludes.

**Irrigation events:** 7 for `GA-Z1-FLOW` and 4 for `GA-Z2-FLOW`:

| Device | Start (UTC) | End (UTC) | Readings | Litres |
|---|---|---|---:|---:|
| GA-Z1-FLOW | 2026-11-10T00:45:00Z | 2026-11-10T01:30:00Z | 4 | 1828.6 |
| GA-Z1-FLOW | 2026-11-10T12:45:00Z | 2026-11-10T13:00:00Z | 2 | 929.4 |
| GA-Z1-FLOW | 2026-11-11T00:45:00Z | 2026-11-11T01:30:00Z | 4 | 1810.7 |
| GA-Z1-FLOW | 2026-11-11T12:45:00Z | 2026-11-11T13:00:00Z | 2 | 866.4 |
| GA-Z1-FLOW | 2026-11-12T00:45:00Z | 2026-11-12T00:45:00Z | 1 | 402.5 |
| GA-Z1-FLOW | 2026-11-12T01:15:00Z | 2026-11-12T01:30:00Z | 2 | 925.1 |
| GA-Z1-FLOW | 2026-11-12T12:45:00Z | 2026-11-12T13:00:00Z | 2 | 882.1 |
| GA-Z2-FLOW | 2026-11-10T00:15:00Z | 2026-11-10T01:30:00Z | 6 | 3605.0 |
| GA-Z2-FLOW | 2026-11-11T00:15:00Z | 2026-11-11T01:30:00Z | 6 | 3599.1 |
| GA-Z2-FLOW | 2026-11-11T10:45:00Z | 2026-11-11T11:15:00Z | 3 | 1805.4 |
| GA-Z2-FLOW | 2026-11-12T00:15:00Z | 2026-11-12T01:30:00Z | 6 | 3600.4 |


## Limitations and further improvements

The API is not yet integrated into Docker Compose. Gap/event responses and report date
spans are not capped, and cursor pagination does not provide a consistent snapshot.

With an additional week, priorities would be completing combined Docker startup,
adding read-access authorization and hashed gateway keys with rotation, bounding large
requests and reports, adding structured request logging, and running PostgreSQL-backed
checks in CI.
