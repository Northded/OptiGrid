import hashlib
from contextlib import AsyncExitStack
from uuid import uuid4

import httpx
import pytest
from argon2 import PasswordHasher

from app.auth import cookie_name
from app.database import connection
from app.main import app

pytestmark = pytest.mark.anyio
credentials = {"email": "Operator@Example.org", "password": "test passphrase 123"}
auth = "/api/auth"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def clients(db):
    def isolated_connection():
        with db.transaction():
            yield db

    app.dependency_overrides[connection] = isolated_connection
    try:
        async with AsyncExitStack() as stack:
            yield [
                await stack.enter_async_context(httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="https://optigrid.test"
                ))
                for _ in range(3)
            ]
    finally:
        app.dependency_overrides.pop(connection)


async def test_register_sign_out_and_sign_back_in(clients, db):
    browser, replay, _ = clients
    response = await browser.post(f"{auth}/register", json=credentials)
    assert response.status_code == 201
    assert response.json()["email"] == "operator@example.org"
    assert response.headers["cache-control"] == "no-store"
    cookie = response.headers["set-cookie"].lower()
    for flag in ("httponly", "samesite=strict", "secure", "path=/api", "max-age=86400"):
        assert flag in cookie
    token = browser.cookies[cookie_name]
    password_hash, token_hash = db.execute(
        "SELECT password_hash, token_hash FROM users JOIN user_sessions ON users.id = user_id"
    ).fetchone()
    assert password_hash.startswith("$argon2id$")
    assert PasswordHasher().verify(password_hash, credentials["password"])
    assert token_hash == hashlib.sha256(token.encode()).hexdigest()
    for private in (credentials["password"], token, password_hash, token_hash):
        assert private not in response.text
        assert private not in (await browser.get(f"{auth}/sessions")).text
    assert (await browser.get(f"{auth}/me")).json() == response.json()
    assert (await browser.post(f"{auth}/logout")).status_code == 204
    assert cookie_name not in browser.cookies
    assert (await browser.post(f"{auth}/logout")).status_code == 204
    replay.cookies.set(cookie_name, token)
    assert (await replay.get(f"{auth}/me")).status_code == 401
    assert (await browser.post(f"{auth}/login", json=credentials)).status_code == 200
    assert browser.cookies[cookie_name] != token


async def test_duplicate_and_invalid_credentials(clients):
    browser, other, _ = clients
    await browser.post(f"{auth}/register", json=credentials)
    duplicate = credentials | {"email": "operator@example.org"}
    assert (await other.post(f"{auth}/register", json=duplicate)).status_code == 409
    wrong = await other.post(f"{auth}/login", json=credentials | {"password": "wrong passphrase"})
    unknown = await other.post(f"{auth}/login", json=credentials | {"email": "new@example.org"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    for values in ({"email": "invalid"}, {"password": "short"}, {"password": " " * 12},
                   {"password": "0" * 129}, {"password": ["sensitive"]}):
        body = credentials | values
        response = await other.post(f"{auth}/register", json=body)
        assert response.status_code == 422
        assert str(body["password"]) not in response.text
        assert "sensitive" not in response.text
    assert not other.cookies


async def test_rotation_and_expiry(clients, db):
    browser, old, _ = clients
    await browser.post(f"{auth}/register", json=credentials)
    old.cookies.set(cookie_name, browser.cookies[cookie_name])
    await browser.post(f"{auth}/login", json=credentials)
    assert (await old.get(f"{auth}/me")).status_code == 401
    db.execute(
        """UPDATE user_sessions SET created_at = now() - interval '2 days',
           expires_at = now() - interval '1 day' WHERE revoked_at IS NULL"""
    )
    for path in (f"{auth}/me", f"{auth}/sessions", "/api/cameras"):
        assert (await browser.get(path)).status_code == 401
    assert (await browser.delete(f"{auth}/sessions/others")).status_code == 401


async def test_revoke_one_or_all_other_sessions(clients):
    first, second, third = clients
    await first.post(f"{auth}/register", json=credentials)
    other = await second.post(f"{auth}/login", json=credentials)
    await third.post(f"{auth}/login", json=credentials)
    url = f"{auth}/sessions"
    sessions = (await first.get(url)).json()
    assert len(sessions) == 3
    assert [s["current"] for s in sessions] == [True, False, False]
    assert (await first.delete(f"{url}/{other.json()['session_id']}")).status_code == 204
    assert (await second.get(f"{auth}/me")).status_code == 401
    assert len((await first.get(url)).json()) == 2
    assert (await first.delete(f"{url}/others")).status_code == 204
    assert (await third.get(f"{auth}/me")).status_code == 401
    assert (await first.get(url)).json() == sessions[:1]
    assert (await first.delete(f"{url}/{sessions[0]['id']}")).status_code == 204
    assert cookie_name not in first.cookies


async def test_users_cannot_access_other_sessions_or_cameras(clients, db):
    first, second, _ = clients
    owner = (await first.post(f"{auth}/register", json=credentials)).json()
    await second.post(f"{auth}/register", json=credentials | {"email": "second@example.org"})
    db.execute(
        "INSERT INTO cameras (owner_id, inventory_code, name) VALUES (%s, 'A1', 'Front')",
        (owner["id"],),
    )
    assert (await second.get("/api/cameras")).json() == []
    assert (await first.get("/api/cameras")).json()[0]["name"] == "Front"
    assert len((await second.get(f"{auth}/sessions")).json()) == 1
    for key in [owner["session_id"], uuid4()]:
        assert (await second.delete(f"{auth}/sessions/{key}")).status_code == 404
    await second.delete(f"{auth}/sessions/others")
    assert (await first.get(f"{auth}/me")).status_code == 200


async def test_reject_cross_origin_changes(clients):
    browser = clients[0]
    foreign = {"Origin": "https://foreign.test"}
    response = await browser.post(f"{auth}/register", json=credentials, headers=foreign)
    assert response.status_code == 403
    await browser.post(f"{auth}/register", json=credentials, headers={"Origin": "https://optigrid.test"})
    assert (await browser.post(f"{auth}/logout", headers=foreign)).status_code == 403
    assert (await browser.delete(f"{auth}/sessions/others", headers=foreign)).status_code == 403
    assert (await browser.get(f"{auth}/me")).status_code == 200
