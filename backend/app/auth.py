import hashlib
import re
import secrets
from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, SecretStr, field_validator

from .database import Database

router = APIRouter(prefix="/api/auth", tags=["auth"])
cookie_name = "optigrid_session"
lifetime = timedelta(days=1)
hasher = PasswordHasher(memory_cost=32768, time_cost=3, parallelism=1)
dummy_hash = hasher.hash(secrets.token_urlsafe(32))


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    password: SecretStr

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: SecretStr) -> SecretStr:
        if not 12 <= len(value.get_secret_value()) <= 128:
            raise ValueError("Invalid password length")
        return value


class Account(BaseModel):
    id: UUID
    email: str
    session_id: UUID
    expires_at: datetime


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def request_hash(request: Request) -> str | None:
    token = request.cookies.get(cookie_name, "")
    if re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return token_hash(token)
    return None


def current_account(request: Request, db: Database) -> Account:
    row = db.execute(
        """SELECT u.id, u.email_normalized, s.id, s.expires_at
           FROM user_sessions s JOIN users u ON u.id = s.user_id
           WHERE s.token_hash = %s AND s.revoked_at IS NULL AND s.expires_at > now()""",
        (request_hash(request),),
    ).fetchone()
    if not row:
        raise HTTPException(401, "Требуется вход в аккаунт.")
    return Account(id=row[0], email=row[1], session_id=row[2], expires_at=row[3])


CurrentAccount = Annotated[Account, Depends(current_account)]


def clear_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        cookie_name, path="/api", httponly=True, samesite="strict",
        secure=request.url.scheme == "https",
    )


def revoke_current(request: Request, db: Database) -> None:
    db.execute(
        """UPDATE user_sessions SET revoked_at = clock_timestamp()
           WHERE token_hash = %s AND revoked_at IS NULL""",
        (request_hash(request),),
    )


def sign_in(
    user_id: UUID, email: str, request: Request, response: Response, db: Database
) -> Account:
    revoke_current(request, db)
    token = secrets.token_urlsafe(32)
    session_id, expires_at = db.execute(
        """INSERT INTO user_sessions (user_id, token_hash, expires_at)
           VALUES (%s, %s, now() + %s) RETURNING id, expires_at""",
        (user_id, token_hash(token), lifetime),
    ).fetchone()
    response.set_cookie(
        cookie_name, token, max_age=int(lifetime.total_seconds()), path="/api",
        httponly=True, samesite="strict", secure=request.url.scheme == "https",
    )
    return Account(id=user_id, email=email, session_id=session_id, expires_at=expires_at)


@router.post("/register", status_code=201)
def register(data: Credentials, request: Request, response: Response, db: Database) -> Account:
    email = data.email.lower()
    password = data.password.get_secret_value()
    if not password.strip():
        raise HTTPException(422, "Пароль не может состоять только из пробелов.")
    row = db.execute(
        """INSERT INTO users (email_normalized, password_hash) VALUES (%s, %s)
           ON CONFLICT (email_normalized) DO NOTHING RETURNING id""",
        (email, hasher.hash(password)),
    ).fetchone()
    if not row:
        raise HTTPException(409, "Аккаунт с таким адресом уже существует.")
    return sign_in(row[0], email, request, response, db)


@router.post("/login")
def login(data: Credentials, request: Request, response: Response, db: Database) -> Account:
    email = data.email.lower()
    row = db.execute(
        "SELECT id, password_hash FROM users WHERE email_normalized = %s", (email,)
    ).fetchone()
    password = data.password.get_secret_value()
    try:
        valid = hasher.verify(row[1] if row else dummy_hash, password)
    except VerifyMismatchError:
        valid = False
    if not valid or not row:
        raise HTTPException(401, "Неверная почта или пароль.")
    if hasher.check_needs_rehash(row[1]):
        db.execute(
            "UPDATE users SET password_hash = %s WHERE id = %s AND password_hash = %s",
            (hasher.hash(password), row[0], row[1]),
        )
    return sign_in(row[0], email, request, response, db)


@router.get("/me")
def me(account: CurrentAccount) -> Account:
    return account


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Database) -> None:
    revoke_current(request, db)
    clear_cookie(response, request)
