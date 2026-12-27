import os
from pathlib import Path
from tempfile import TemporaryFile
from typing import Literal

import psycopg
from fastapi import FastAPI, Response, status
from pydantic import BaseModel

app = FastAPI(
    title="OptiGrid",
    version="0.1.0",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    redoc_url=None,
)


class Readiness(BaseModel):
    status: Literal["ready", "unavailable"]
    database: bool
    storage: bool


def database_ready() -> bool:
    # libpq takes the connection parameters from the PG* environment variables.
    try:
        with psycopg.connect(connect_timeout=3, options="-c statement_timeout=2000") as db:
            return db.execute("SELECT 1").fetchone() == (1,)
    except psycopg.Error:
        return False


def storage_ready() -> bool:
    directory = Path(os.environ.get("STORAGE_PATH", "/data"))
    try:
        with TemporaryFile(dir=directory) as probe:
            probe.write(b"ok")
            probe.seek(0)
            return probe.read() == b"ok"
    except OSError:
        return False


@app.get("/api/health/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/health/ready", responses={503: {"model": Readiness}})
def ready(response: Response) -> Readiness:
    database = database_ready()
    storage = storage_ready()
    available = database and storage
    if not available:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    response.headers["Cache-Control"] = "no-store"
    return Readiness(
        status="ready" if available else "unavailable",
        database=database,
        storage=storage,
    )
