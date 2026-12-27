import asyncio
from unittest.mock import Mock

import httpx
import psycopg
import pytest

from app import main


def get(path: str) -> httpx.Response:
    async def request():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get(path)

    return asyncio.run(request())


def test_liveness_does_not_require_dependencies(monkeypatch):
    monkeypatch.setattr(main, "database_ready", lambda: pytest.fail("database probe"))
    monkeypatch.setattr(main, "storage_ready", lambda: pytest.fail("file probe"))
    response = get("/api/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("database", [True, False])
@pytest.mark.parametrize("storage", [True, False])
def test_readiness(monkeypatch, tmp_path, database, storage):
    monkeypatch.setattr(main, "database_ready", lambda: database)
    directory = tmp_path if storage else tmp_path / "missing"
    monkeypatch.setenv("STORAGE_PATH", str(directory))

    response = get("/api/health/ready")
    ready = database and storage
    assert response.status_code == (200 if ready else 503)
    assert response.json() == {
        "status": "ready" if ready else "unavailable",
        "database": database,
        "storage": storage,
    }
    assert not list(tmp_path.iterdir())


def test_connection_error_stays_private(monkeypatch, tmp_path):
    connect = Mock(side_effect=psycopg.OperationalError("private connection details"))
    monkeypatch.setattr(main.psycopg, "connect", connect)
    monkeypatch.setenv("STORAGE_PATH", str(tmp_path))
    response = get("/api/health/ready")
    assert response.status_code == 503
    assert response.json()["database"] is False
    assert "private connection details" not in response.text
