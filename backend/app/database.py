from collections.abc import Iterator
from typing import Annotated

import psycopg
from fastapi import Depends


def connection() -> Iterator[psycopg.Connection]:
    with psycopg.connect(connect_timeout=3) as db:
        yield db


Database = Annotated[psycopg.Connection, Depends(connection, scope="function")]
