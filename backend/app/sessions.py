from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from .auth import CurrentAccount, clear_cookie
from .database import Database

router = APIRouter(prefix="/api/auth/sessions", tags=["sessions"])


class Session(BaseModel):
    id: UUID
    created_at: datetime
    expires_at: datetime
    current: bool


@router.get("")
def sessions(account: CurrentAccount, db: Database) -> list[Session]:
    rows = db.execute(
        """SELECT id, created_at, expires_at FROM user_sessions
           WHERE user_id = %s AND revoked_at IS NULL AND expires_at > now()
           ORDER BY (id = %s) DESC, created_at DESC, id""",
        (account.id, account.session_id),
    )
    return [
        Session(id=key, created_at=start, expires_at=end, current=key == account.session_id)
        for key, start, end in rows
    ]


@router.delete("/others", status_code=204)
def revoke_others(account: CurrentAccount, db: Database) -> None:
    db.execute(
        """UPDATE user_sessions SET revoked_at = clock_timestamp()
           WHERE user_id = %s AND id <> %s AND revoked_at IS NULL AND expires_at > now()""",
        (account.id, account.session_id),
    )


@router.delete("/{session_id}", status_code=204)
def revoke(
    session_id: UUID, request: Request, response: Response, account: CurrentAccount, db: Database
) -> None:
    revoked = db.execute(
        """UPDATE user_sessions SET revoked_at = clock_timestamp()
           WHERE id = %s AND user_id = %s AND revoked_at IS NULL AND expires_at > now()
           RETURNING id""",
        (session_id, account.id),
    ).fetchone()
    if not revoked:
        raise HTTPException(404, "Активный сеанс не найден.")
    if session_id == account.session_id:
        clear_cookie(response, request)
