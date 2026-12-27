from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel

from .auth import CurrentAccount
from .database import Database

router = APIRouter(prefix="/api/cameras", tags=["cameras"])


class Camera(BaseModel):
    id: UUID
    inventory_code: str
    name: str
    description: str | None


@router.get("")
def cameras(account: CurrentAccount, db: Database) -> list[Camera]:
    rows = db.execute(
        """SELECT id, inventory_code, name, description FROM cameras
           WHERE owner_id = %s ORDER BY name, id""",
        (account.id,),
    )
    return [
        Camera(id=key, inventory_code=code, name=name, description=description)
        for key, code, name, description in rows
    ]
