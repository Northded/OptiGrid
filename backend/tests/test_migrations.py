import os
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg.errors import CheckViolation, ForeignKeyViolation, UniqueViolation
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


@contextmanager
def rejected(db, error):
    with pytest.raises(error), db.transaction():
        yield
        db.execute("SET CONSTRAINTS ALL IMMEDIATE")


def insert(db, table, **values):
    fields = ", ".join(values)
    placeholders = ", ".join(["%s"] * len(values))
    return db.execute(
        f"INSERT INTO {table} ({fields}) VALUES ({placeholders}) RETURNING id",
        tuple(values.values()),
    ).fetchone()[0]


def create_user(db):
    return insert(db, "users", email_normalized=f"{uuid4()}@example.test", password_hash="hash")


def create_inputs(db):
    camera = insert(db, "cameras", owner_id=create_user(db), inventory_code="A1", name="USB")
    profile = insert(
        db, "calibration_profiles", camera_id=camera, name="VGA", image_width=640,
        image_height=480, image_topic="/image", model_code="pinhole-radtan",
        target_yaml="target_type: aprilgrid",
    )
    dataset = insert(
        db, "calibration_datasets", camera_id=camera, storage_key=str(uuid4()),
        original_name="capture.bag", size_bytes=1234, captured_on="2026-01-01",
    )
    return dict(camera_id=camera, profile_id=profile, dataset_id=dataset, profile_snapshot="{}")


def claim(db, job, worker):
    db.execute(
        """UPDATE calibration_jobs SET status = 'running', worker_id = %s,
           started_at = now(), deadline_at = now() + interval '1 minute' WHERE id = %s""",
        (worker, job),
    )


def add_result(db, job, profile):
    db.execute(
        """INSERT INTO calibration_results (job_id, profile_id, yaml_key, pdf_key)
           VALUES (%s, %s, %s, %s)""",
        (job, profile, f"{job}.yaml", f"{job}.pdf"),
    )


def test_upgrade_preserves_data_and_downgrade_removes_tables(schema):
    config, db = schema
    command.upgrade(config, "0001")
    inputs = create_inputs(db)
    command.upgrade(config, "head")
    job = insert(db, "calibration_jobs", **inputs)
    command.upgrade(config, "head")
    assert db.execute("SELECT id FROM calibration_jobs").fetchall() == [(job,)]
    db.execute("SET CONSTRAINTS ALL IMMEDIATE")
    command.downgrade(config, "0001")
    assert db.execute("SELECT id FROM cameras").fetchall() == [(inputs["camera_id"],)]
    command.downgrade(config, "base")
    tables = db.execute("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")
    assert tables.fetchall() == [("alembic_version",)]
    command.upgrade(config, "head")


def test_accounts_sessions_and_inventory(db):
    user = create_user(db)
    email = db.execute("SELECT email_normalized FROM users").fetchone()[0]
    with rejected(db, UniqueViolation):
        insert(db, "users", email_normalized=email, password_hash="hash")
    for owner in [user, create_user(db)]:
        insert(db, "cameras", owner_id=owner, inventory_code="01", name="USB")
    with rejected(db, UniqueViolation):
        insert(db, "cameras", owner_id=user, inventory_code="01", name="Other")
    with rejected(db, CheckViolation):
        insert(db, "user_sessions", user_id=user, token_hash="token", expires_at="2000-01-01")
    insert(db, "user_sessions", user_id=user, token_hash="token", expires_at="infinity")
    with rejected(db, UniqueViolation):
        insert(db, "user_sessions", user_id=user, token_hash="token", expires_at="infinity")


def test_inputs_and_history(db):
    inputs = create_inputs(db)
    other = create_inputs(db)
    job = insert(db, "calibration_jobs", **inputs)
    for field in ("dataset_id", "profile_id"):
        with rejected(db, ForeignKeyViolation):
            insert(db, "calibration_jobs", **(inputs | {field: other[field]}))
    with rejected(db, CheckViolation):
        db.execute("UPDATE calibration_datasets SET size_bytes = 0")
    with rejected(db, CheckViolation):
        db.execute("UPDATE calibration_profiles SET image_width = -1")
    with rejected(db, ForeignKeyViolation):
        db.execute("DELETE FROM calibration_datasets WHERE id = %s", (inputs["dataset_id"],))
    with rejected(db, CheckViolation):
        db.execute("UPDATE calibration_jobs SET retry_of_job_id = id")
    with rejected(db, ForeignKeyViolation):
        insert(db, "calibration_jobs", retry_of_job_id=job, **other)
    assert insert(db, "calibration_jobs", retry_of_job_id=job, **inputs) != job


@pytest.mark.parametrize("invalid", [
    {"status": "unknown"},
    {"status": "running"},
    {"profile_snapshot": "[]"},
    {"error_code": "timeout"},
])
def test_invalid_queue_entry(db, invalid):
    with rejected(db, CheckViolation):
        insert(db, "calibration_jobs", **(create_inputs(db) | invalid))


def test_worker_assignment_and_events(db):
    inputs = create_inputs(db)
    first, second = [insert(db, "calibration_jobs", **inputs) for _ in range(2)]
    worker = insert(db, "workers", code="one", credential_hash="a")
    other = insert(db, "workers", code="two", credential_hash="b")
    claim(db, first, worker)
    with rejected(db, UniqueViolation):
        claim(db, second, worker)
    claim(db, second, other)
    event = dict(job_id=first, event_type="claimed", status_after="running")
    insert(db, "calibration_job_events", worker_id=worker, **event)
    with rejected(db, ForeignKeyViolation):
        insert(db, "calibration_job_events", worker_id=other, **event)
    with rejected(db, CheckViolation):
        db.execute("UPDATE calibration_job_events SET status_after = 'failed'")
    with rejected(db, CheckViolation):
        db.execute("UPDATE calibration_jobs SET status = 'failed', finished_at = now()")
    db.execute(
        """UPDATE calibration_jobs SET status = 'failed', finished_at = now(),
           error_code = 'timeout' WHERE id = %s""", (first,)
    )
    claim(db, insert(db, "calibration_jobs", **inputs), worker)


def test_success_and_working_result_are_consistent(db):
    inputs = create_inputs(db)
    profile = inputs["profile_id"]
    other = create_inputs(db)["profile_id"]
    job = insert(db, "calibration_jobs", **inputs)
    claim(db, job, insert(db, "workers", code="one", credential_hash="a"))
    finish = """UPDATE calibration_jobs SET status = 'succeeded',
                finished_at = now(), kalibr_version = 'test' WHERE id = %s"""
    with rejected(db, CheckViolation):
        db.execute(finish, (job,))
    with rejected(db, CheckViolation):
        add_result(db, job, profile)
    with rejected(db, ForeignKeyViolation):
        add_result(db, job, other)
    add_result(db, job, profile)
    db.execute(finish, (job,))
    db.execute("SET CONSTRAINTS ALL IMMEDIATE")
    with rejected(db, CheckViolation):
        db.execute("DELETE FROM calibration_results")
    select = "INSERT INTO profile_working_results (profile_id, job_id) VALUES (%s, %s)"
    with rejected(db, ForeignKeyViolation):
        db.execute(select, (other, job))
    db.execute(select, (profile, job))
    with rejected(db, UniqueViolation):
        db.execute(select, (profile, job))
