# Field Telemetry API

This is a backend for collecting readings from irrigation sensors. A farm gateway sends
readings to the API, which checks them, saves valid measurements, and records why invalid
ones were rejected. The stored data can then answer three questions:

- How much water did a zone use each day?
- When was irrigation running?
- Where are sensor readings missing?

The project uses Python 3.12, FastAPI, Pydantic, SQLAlchemy, PostgreSQL, Alembic, and pytest.
There is no separate frontend; the API can be explored through Swagger UI.

## Run the project

### 1. Prepare the environment

Install Docker with Docker Compose and start Docker Desktop if using Windows.
From the repository root, copy the example configuration:

```powershell
Copy-Item .env.example .env
```

On Linux or macOS, use `cp .env.example .env` instead. Do not replace an existing `.env`
if it already contains your working settings.

Edit `.env` and choose a local database password. `POSTGRES_PASSWORD` is used by Docker.
`DATABASE_URL` is for running Python directly on the host. Use the same password in both.
The example password is a placeholder, not a production credential.

Inside Docker, the API connects to `db:5432`; on the host, PostgreSQL is available at
`localhost:5433`. Compose supplies the container connection URL automatically. If the
password contains URL characters such as `@`, `:`, `/`, or `%`, set `DOCKER_DATABASE_URL`
with a URL-encoded password as shown in `.env.example`. Keep `POSTGRES_PASSWORD` unencoded.

Place the provided assignment files here:

```text
data/seed.json
data/telemetry.jsonl
```

These files are not committed. The `data` directory is mounted read-only into the API
container, so it is not necessary to rebuild the image when the input files change.

### 2. Start the API and database

```powershell
docker compose up --build -d
```

`docker compose up` also builds the image if it does not exist. Use `--build` after code
changes. Compose starts PostgreSQL, waits for its health check, then starts the API.
The API runs `alembic upgrade head` before serving requests, so a fresh database gets
its tables automatically. A failed migration prevents the API from starting.

Open:

- Swagger UI: <http://localhost:8000/docs>
- Health check: <http://localhost:8000/health>

The health response is `{"status":"ok"}`. This checks the API process; it is not an
ongoing database connectivity check. To inspect startup:

```powershell
docker compose ps
docker compose logs api
```

### 3. Load farms, zones, and devices

```powershell
docker compose exec api python -m scripts.seed
```

On a fresh database this creates two farms, three zones, and five devices. Running it
again creates no duplicates. If the seed conflicts with existing configuration, the
command fails without saving partial changes. Seeding is separate from startup so the
service can run even when the assignment files have not been provided yet.

### 4. Replay the sensor readings

```powershell
docker compose exec api python -m scripts.replay
```

The script reads the JSONL file, sends batches of 100 to the API, and prints accepted,
duplicate, and rejection counts. It reads Green Acres' gateway key from the seed file.
Optional arguments are `--url`, `--seed`, and `--data`.

Running the replay again is safe: already-stored readings count as duplicates.

### 5. Run the tests

```powershell
docker compose exec api python -m pytest -q
```

Tests use a separate temporary schema in PostgreSQL. They create their own tables and
remove that schema afterward, without deleting application data. The database user needs
permission to create schemas. The dataset test is skipped if the supplied files are absent.

Verified in the Python 3.12 Docker image: **91 tests passed**. The installed Starlette/httpx
combination emits one deprecation warning; it does not prevent the tests from running.

### Automated checks on GitHub

The GitHub Actions workflow runs pytest on every push and pull request using Python 3.12
and a temporary PostgreSQL 16 database. Tests apply migrations in an isolated schema.
The workflow uses its own test credentials; it does not access the local `.env` or database.

Open the repository's **Actions** tab and select **Tests** to see the result and logs.
A failed test makes the run fail. The supplied-dataset test skips on GitHub because the
confidential input files are not committed; run it locally with those files present.
The workflow can also be started manually using **Run workflow** in the Actions tab.

### Stop the service

```powershell
docker compose down
```

The database is kept in a named Docker volume and survives container recreation.
`docker compose down --volumes` deletes that data; use it only for an intentional reset.
Changing the password in `.env` does not change the password of an existing database volume.

## Run Python locally instead

For development, the database can stay in Docker while the API runs on the host.
Stop the API container first if it is using port 8000:

```powershell
docker compose stop api
docker compose up -d db
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
$env:PGCONNECT_TIMEOUT = '5'
.venv/Scripts/python.exe -m alembic upgrade head
.venv/Scripts/python.exe -m scripts.seed
.venv/Scripts/python.exe -m uvicorn app.main:app --reload
```

These commands use PowerShell. On Linux or macOS, use `.venv/bin/python` instead of
`.venv/Scripts/python.exe` and `export PGCONNECT_TIMEOUT=5` for the timeout setting.
The existing virtual environment can be reused; it does not need recreating each time.

## How a reading moves through the API

A reading contains a device ID, a sequence number, the measurement time, and a value.
For a flow meter, the value is litres delivered during the previous 15 minutes. For a
moisture sensor, it is a percentage.

1. The telemetry router receives the batch and gets a database session.
2. `authenticate_gateway()` uses the gateway header to identify the farm.
3. `validate_reading()` checks each reading in the required order. It stops at the first
   failure for that reading, but continues with the rest of the batch.
4. `ingest()` inserts valid readings and records rejected payloads with their reasons.
5. Both sets of changes commit together, and the API returns the counts. If a database
   write fails, the transaction rolls back instead of acknowledging unsaved data.

The pair `(device_id, seq)` identifies a reading. PostgreSQL enforces this with a primary
key. `ON CONFLICT DO NOTHING` handles retries and simultaneous uploads without storing
another copy or overwriting the original value. The sequence is not used to require
arrival order: late readings are valid.

## Endpoints and manual checks

Use **Authorize** in Swagger UI to enter a gateway key from your local seed file.
In `data/seed.json`, each farm has a `gateway_key` field. Seeding stores that key in
the `farms` table. It identifies the farm sending readings; it is separate from the
PostgreSQL password in `.env`.
Only telemetry ingestion requires the `X-Gateway-Key` header. GET requests have no body.

| Method and path | Parameters | What it returns |
|---|---|---|
| `GET /health` | None | API status |
| `POST /telemetry` | Gateway header and a `readings` JSON array | Accepted and duplicate counts, plus rejection indices and reasons |
| `GET /devices/{device_id}/readings` | Optional `from`, `to`, `limit`, `cursor` | Ordered readings and a cursor for the next page |
| `GET /devices/{device_id}/gaps` | Device ID | Gaps greater than 30 minutes |
| `GET /zones/{zone_id}/daily` | Required `from` and `to` dates | Daily water, moisture, and completeness |
| `GET /zones/{zone_id}/irrigation-events` | Required `from` and `to` dates | Positive-flow runs in that range |
| `GET /farms/{farm_id}/rejections` | Optional `reason`, `limit`, `after_id` | Stored rejection history |

### Send a batch

In Swagger, try `POST /telemetry` with the Green Acres gateway key and this body:

```json
{
  "readings": [
    {"device_id":"GA-Z1-FLOW","seq":900001,"ts":"2026-11-10T00:00:00Z","value":12.5},
    {"device_id":"GA-Z1-MOIST","seq":900001,"ts":"2026-11-10T00:00:00Z","value":120}
  ]
}
```

Expected first response, with HTTP 200:

```json
{
  "accepted":1,
  "duplicates":0,
  "rejected":[{"index":1,"reason":"out_of_range"}]
}
```

Send it again: accepted becomes 0, duplicates becomes 1, and the same rejected item is
reported without creating another audit record. This sample adds a valid reading to the
November 10 report, so do not expect the unchanged dataset totals after adding it.

Missing or wrong gateway keys return 401. More than 500 readings returns 413. A malformed
request body returns 422. An invalid reading inside a valid batch is instead reported in
that batch's HTTP 200 response.

### Read and compare results

After replaying the supplied data, try these in Swagger:

| Request | Expected result with only the supplied dataset loaded |
|---|---|
| Readings for `GA-Z1-FLOW`, `limit=2` | Two readings and a non-null `next_cursor`; reuse it with the same filters |
| Gaps for `GA-Z2-MOIST` | One gap with eight missing readings |
| Zone 1 daily, `from=2026-11-10`, `to=2026-11-10` | 2758.0 litres, average moisture 34.5, minimum moisture 26.1 |
| Zone 1 events, `from=2026-11-10`, `to=2026-11-12` | Seven events |
| Green Acres rejections, `reason=out_of_range` | Two records |

Use the actual numeric farm/zone IDs from the database, rather than assuming their values.
Unknown resources return 404. Invalid date ranges, limits, or cursors return 422. Existing
resources with no measurements return empty results; daily reports include empty days.

To inspect the database:

```powershell
docker compose exec db psql -U postgres -d telemetry
```

```sql
SELECT f.id AS farm_id, f.name AS farm, z.id AS zone_id, z.name AS zone
FROM farms f JOIN zones z ON z.farm_id = f.id ORDER BY f.id, z.id;

SET TIME ZONE 'UTC';
SELECT device_id, seq, ts, value FROM readings ORDER BY device_id, ts, seq LIMIT 10;
SELECT reason, count(*) FROM rejections GROUP BY reason ORDER BY reason;
```

Type `\q` to leave psql.

## Database design

```text
Farm -> Zone -> Device -> Reading
Farm -> Rejection
```

| Table | What one row stores | Main constraints |
|---|---|---|
| `farms` | A farm's name, timezone, and gateway key | Unique name and key |
| `zones` | An irrigation area and the farm it belongs to | Farm foreign key, positive finite area, name unique within that farm |
| `devices` | A sensor and its zone | String primary key, zone foreign key, supported device type |
| `readings` | One accepted measurement | Device foreign key, unique `(device_id, seq)`, value between 0 and 2000 |
| `rejections` | A rejected payload, reason, and first receipt time | Farm foreign key, unique farm/fingerprint pair |
| `alembic_version` | Current schema revision | Managed by Alembic |

Moisture's stricter maximum of 100 is checked in the ingestion service because it depends
on the device type. Seed validation checks IANA timezones before saving the configuration.
Timestamps use PostgreSQL `timestamptz`; API timestamp fields are returned in UTC.

Indexes on foreign keys support ownership lookups. `(device_id, ts, seq)` supports ordered
reading queries. Rejection indexes support farm/time and farm/reason queries. Raw rejected
payloads use JSON rather than JSONB so escaped null characters can be retained.

## Calculations and assumptions

### Validation and rejection history

Validation checks farm ownership, a timezone-aware ISO timestamp, the five-minute future
limit, and the device's allowed value range before duplicate handling. Sequences must be
signed 64-bit integers; invalid ones receive the additional reason `invalid_sequence`.
Booleans and numeric strings are not measurement values. NaN/Infinity are invalid JSON
numbers and reject the request.

Identical invalid payloads are stored once per farm and reason, following the requirement
that replaying a batch stores nothing new. A fingerprint is a hash used to recognize that
same input. Every rejected occurrence still appears in the response. Original payloads,
including invalid timestamp strings, are preserved as JSON values rather than raw bytes.

### Reading pages

Readings are sorted by timestamp, then sequence number to break ties. A cursor remembers
the last returned pair, so the next page starts after it. Filters use `from <= ts < to`.
The default page size is 100, with a maximum of 500. Reuse the same device and filters.
A cursor is not a snapshot: restart pagination to include late inserts before its position.

Rejections use ascending IDs and `after_id` pagination, also with a default limit of 100
and maximum of 500. Keep the farm and reason filter the same between pages.

### Daily reports

`from` and `to` are inclusive dates in the farm's timezone. Each local midnight is converted
to UTC separately, so daylight-saving changes are handled. SQL groups readings by device
and local day; Python combines those totals and fills empty days. This avoids transferring
all individual readings just to calculate a daily report.

Water is the sum of flow values. Moisture reports average and minimum; if several moisture
sensors exist, every reading contributes equally to the average. Missing moisture is null,
not zero. Completeness is `reading count / 96 * 100` per device. It is not capped, including
on daylight-saving days. Decimal arithmetic and half-up rounding give one decimal place
for moisture and completeness.

### Gaps and irrigation events

These use ordinary Python loops over readings in time order. The rules are small enough
to follow directly, and the database fetches readings in batches.

- A gap requires more than 30 minutes between adjacent readings. Missing samples are
  `floor(elapsed minutes / 15) - 1`; a partial trailing interval is ignored. No gap is
  inferred before the first or after the last stored reading.
- An event is a run of positive flow readings from one device. Zero flow or a separation
  greater than 15 minutes ends it. Its end is the last positive reading's timestamp.
- A single reading is a valid event. Midnight within the requested range does not split
  a run. Events crossing the requested range boundaries are clipped to that range.

A 30-minute separation therefore splits an event but does not appear in the gap endpoint.

## File guide

The code is separated by responsibility: routers handle HTTP, schemas define accepted
and returned data, models describe database tables, and services contain the business rules.

### Application

| File | What it contains |
|---|---|
| `app/main.py` | Creates the FastAPI app, registers routers, defines `/health`, and turns request errors into JSON responses. |
| `app/config.py` | Loads the database URL from environment variables or `.env`. |
| `app/database.py` | Creates the database engine and session factory. `get_db()` supplies a session to each request and closes it afterward. |
| `app/models/entities.py` | The Farm, Zone, Device, Reading, and Rejection models, their relationships, indexes, and constraints. |
| `app/models/__init__.py` | Exports those models and ensures Alembic can discover their table metadata. |
| `app/schemas/seed.py` | Validates the seed document: device types, timezones, area, and unique identifiers. |
| `app/schemas/telemetry.py` | Batch and response models. Rows remain raw until individual validation so one bad reading does not reject the batch. |
| `app/schemas/reports.py` | Reading pages, gaps, daily reports, events, and rejection responses; normalizes response timestamp fields to UTC. |
| `app/routers/telemetry.py` | The POST endpoint, authentication dependency, batch-size check, and call to ingestion. |
| `app/routers/devices.py` | Reading and gap endpoints, including pagination parameters. |
| `app/routers/zones.py` | Daily and event endpoints with date parameters. |
| `app/routers/farms.py` | Rejection-history endpoint with filtering and pagination. |
| `app/services/auth.py` | `authenticate_gateway()` finds the farm for a key or returns 401. |
| `app/services/telemetry.py` | `validate_reading()` checks one measurement; `ingest()` stores a batch and calculates its response counts. |
| `app/services/seed.py` | `seed_database()` adds missing farms, zones, and devices in one transaction and rejects conflicting existing records. |
| `app/services/readings.py` | Device lookup, cursor validation, ordered reading queries, and gap detection. |
| `app/services/analytics.py` | Local-date boundaries, daily aggregation, decimal rounding, and irrigation-event grouping. |
| `app/services/rejections.py` | Farm lookup and filtered, paginated rejection queries. |

`app/__init__.py`, `app/routers/__init__.py`, `app/schemas/__init__.py`, and
`app/services/__init__.py` mark Python packages; they contain no business logic.

### Scripts and migrations

| File | What it contains |
|---|---|
| `scripts/seed.py` | Command-line entry point for loading a seed JSON file, with errors that do not print gateway keys. |
| `scripts/replay.py` | Reads JSONL, uploads batches of 100, and prints API totals. Both scripts accept UTF-8 files with or without a byte-order mark. |
| `scripts/__init__.py` | Makes the scripts runnable with `python -m scripts.seed` and `python -m scripts.replay`. |
| `migrations/env.py` | Connects Alembic to the existing engine and model metadata; also accepts the isolated connection used by tests. |
| `migrations/script.py.mako` | Template for generating future migration files. |
| `migrations/versions/0001_initial_schema.py` | Creates the application tables, constraints, and indexes. |
| `migrations/versions/0002_preserve_raw_json.py` | Changes rejection payload storage from JSONB to JSON to preserve otherwise unsupported escaped characters. |

Migrations are versioned database changes. They let a new database reach the same schema
by running a command instead of manually creating tables. Downgrading the second migration
can fail if stored JSON contains characters JSONB cannot represent; it does not discard them.

### Tests

| File | What it checks |
|---|---|
| `tests/conftest.py` | Shared fixtures: creates an isolated schema, runs migrations, supplies sample farms, and cleans up. |
| `tests/test_validation.py` | Validation order, value boundaries, timestamp conversion, and sequence types. |
| `tests/test_seed_validation.py` | Invalid seed data is rejected before writes. |
| `tests/test_ingestion.py` | Authentication, batch limits, duplicates, six concurrent uploads, rejection history, and transaction rollback. |
| `tests/test_read_apis.py` | Pagination, gaps, daily reports, events, timezones/DST, empty results, and invalid queries. |
| `tests/test_dataset.py` | Replays the supplied dataset twice, checks stored rows, and independently checks daily values and event calculations. |
| `tests/test_migrations.py` | Upgrade/downgrade/upgrade and agreement between models and migrations. |
| `tests/test_scripts.py` | File-encoding behavior of the seed and replay commands. |
| `tests/test_replay_http.py` | Starts a temporary server and runs the actual CLI commands over HTTP, then verifies pagination and stored rejections. |

### Configuration and input files

| File | What it is for |
|---|---|
| `Dockerfile` | Builds the Python image, installs dependencies, uses a non-root runtime user, and runs migrations before Uvicorn. |
| `docker-compose.yml` | Runs the API and PostgreSQL together, with health checks, a database volume, and a read-only dataset mount. |
| `.dockerignore` | Keeps credentials, Git history, virtual environments, and assignment files out of the image build context. |
| `.env.example` | Placeholder settings for a new installation; contains no real credentials. |
| `.env` | Local credentials and connection settings. Ignored by Git and Docker builds. |
| `.gitignore` | Excludes secrets, generated files, local tools, and supplied assignment material from commits. |
| `requirements.txt` | Pinned Python dependencies used locally and in Docker. |
| `alembic.ini` | Migration directory and Alembic configuration; credentials come from application settings. |
| `pytest.ini` | Test discovery and the integration-test marker. |
| `.github/workflows/tests.yml` | Runs tests against PostgreSQL on GitHub for pushes and pull requests. |
| `data/seed.json` | Supplied farm, zone, device, timezone, and gateway-key configuration; not committed. |
| `data/telemetry.jsonl` | Supplied readings, one JSON object per line; not committed. |
| `README.md` | Setup, API behavior, file guide, decisions, and measured results. |

## Dataset results

Results were verified against PostgreSQL through the API using the supplied 1,150-row
file. The ingestion reference time is December 8, 2026; the regression test fixes that
clock to make the results reproducible. The replay CLI uses actual server time.
The same totals were verified by running the replay command inside a fresh Docker stack
on December 9, 2026.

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

## Limitations

- GET endpoints do not require authentication. Read-access authorization could be added.
- Gateway keys are stored in plaintext in the database. Storing key hashes would improve protection if database contents were exposed.
