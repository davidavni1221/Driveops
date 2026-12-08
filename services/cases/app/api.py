"""Cases REST endpoints (spec §4)."""

import sqlite3
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request

from app import db
from app.cases import get_case, update_case
from app.models import CaseDetail, CasePatch

router = APIRouter()


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    yield from db.connection(request.app.state.settings.db_path)


def get_clock(request: Request) -> db.Clock:
    return request.app.state.clock


def get_user(x_demo_user: Annotated[str, Header()] = "operator") -> str:
    # TEMPORARY (step 1-5): who is acting. Step 6 replaces this with the login cookie,
    # before this branch is merged.
    return x_demo_user


Conn = Annotated[sqlite3.Connection, Depends(get_conn)]
Clock = Annotated[db.Clock, Depends(get_clock)]
User = Annotated[str, Depends(get_user)]


@router.get("/cases/{case_id}")
def read_case(case_id: int, conn: Conn) -> CaseDetail:
    return get_case(conn, case_id)


@router.patch("/cases/{case_id}")
def patch_case(case_id: int, body: CasePatch, conn: Conn, clock: Clock, user: User) -> CaseDetail:
    """Investigate, assign, reassign, add a note or resolve. Illegal moves → 409."""
    return update_case(conn, case_id, body, user, clock())
