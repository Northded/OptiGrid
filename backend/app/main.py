import os
from pathlib import Path
from tempfile import TemporaryFile
from typing import Literal

import psycopg
from fastapi import FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import auth, cameras, sessions

app = FastAPI(
    title="OptiGrid",
    version="0.1.0",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    redoc_url=None,
)


app.include_router(auth.router)
app.include_router(sessions.router)
app.include_router(cameras.router)


@app.middleware("http")
async def protect_api(request: Request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        if (origin and origin != str(request.base_url).rstrip("/")) or request.headers.get(
            "sec-fetch-site"
        ) in {"cross-site", "same-site"}:
            return JSONResponse({"detail": "Недопустимый источник запроса."}, status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    message = "Проверьте данные запроса."
    if request.url.path in {"/api/auth/login", "/api/auth/register"}:
        message = "Проверьте адрес почты и длину пароля (от 12 до 128 символов)."
    return JSONResponse({"detail": message}, status_code=422)


@app.exception_handler(psycopg.OperationalError)
async def database_error(request: Request, exc: psycopg.OperationalError):
    return JSONResponse({"detail": "База данных временно недоступна."}, status_code=503)


class Readiness(BaseModel):
    status: Literal["ready", "unavailable"]
    database: bool
    storage: bool


def database_ready() -> bool:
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
    return Readiness(
        status="ready" if available else "unavailable",
        database=database,
        storage=storage,
    )
