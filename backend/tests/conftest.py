import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool


@pytest.fixture
def schema():
    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("TEST_DATABASE_URL is not set")
    engine = create_engine(
        "postgresql+psycopg://", creator=lambda: psycopg.connect(dsn), poolclass=NullPool
    )
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    with engine.connect() as connection:
        namespace = f"test_{uuid4().hex}"
        connection.exec_driver_sql(f"CREATE SCHEMA {namespace}")
        connection.exec_driver_sql(f"SET LOCAL search_path TO {namespace}")
        config.attributes["connection"] = connection
        yield config, connection.connection.driver_connection


@pytest.fixture
def db(schema):
    config, connection = schema
    command.upgrade(config, "head")
    yield connection
    connection.execute("SET CONSTRAINTS ALL IMMEDIATE")
