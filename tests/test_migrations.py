import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect


@pytest.mark.integration
def test_migration_roundtrip_and_metadata(pg_engine, sessions):
    # pg_engine points only at the generated test schema, never the application's tables.
    config = Config("alembic.ini")
    with pg_engine.begin() as connection:
        config.attributes["connection"] = connection
        command.check(config)
        command.downgrade(config, "base")
        assert inspect(connection).get_table_names() == ["alembic_version"]
        command.upgrade(config, "head")
        command.check(config)
