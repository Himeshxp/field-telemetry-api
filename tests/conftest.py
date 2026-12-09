import uuid

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.schemas.seed import SeedData
from app.services.seed import seed_database


@pytest.fixture(scope="session")
def pg_engine():
    # Unique, generated identifier; all test writes and cleanup stay in this schema.
    schema = "test_telemetry_" + uuid.uuid4().hex
    admin = create_engine(settings.database_url, connect_args={"connect_timeout": 5})
    schema_created = False
    try:
        with admin.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        schema_created = True
    except SQLAlchemyError:
        pass
    if not schema_created:
        # Report outside the exception handler so driver connection details are not chained.
        admin.dispose()
        pytest.fail("PostgreSQL test setup failed. Check Docker, DATABASE_URL, and CREATE SCHEMA permission.", pytrace=False)
    engine = create_engine(settings.database_url, connect_args={
        "connect_timeout": 5, "options": f"-csearch_path={schema}",
    })
    try:
        config = Config("alembic.ini")
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


@pytest.fixture
def sessions(pg_engine):
    with pg_engine.begin() as connection:
        for table in reversed(Base.metadata.sorted_tables):
            connection.execute(table.delete())
    return sessionmaker(bind=pg_engine, autoflush=False)


@pytest.fixture
def seed_data():
    # Synthetic fixture: tests never rely on confidential assignment files.
    return SeedData.model_validate({"farms": [
        {"name": "Test Farm", "timezone": "Asia/Kolkata", "gateway_key": "test-key", "zones": [
            {"name": "One", "area_hectares": 2.0, "devices": [
                {"id": "FLOW", "type": "flow_meter"}, {"id": "MOIST", "type": "soil_moisture"},
            ]},
        ]},
        {"name": "Other Farm", "timezone": "UTC", "gateway_key": "other-key", "zones": [
            {"name": "Two", "area_hectares": 1.0, "devices": [{"id": "OTHER", "type": "flow_meter"}]},
        ]},
    ]})


@pytest.fixture
def client(sessions, seed_data):
    with sessions() as db:
        seed_database(db, seed_data)

    def override_db():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()
