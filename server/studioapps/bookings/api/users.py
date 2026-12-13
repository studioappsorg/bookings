"""
Bookings ·
server/studioapps/bookings/api/users.py

/api/v1/users:

the team. Everyone signed in can see who's on it (to book for each other and see the calendar);
only the owner adds, changes or removes people.

Someone who leaves is switched off rather than deleted while they have bookings, so the
account keeps its appointment history. Their future bookings can be moved to someone else.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request, Response
from pydantic import EmailStr, Field

from .. import audit, people
from ..db import transaction
from ..deps import Account, Db, OwnerPrincipal, UserPrincipal
from ..errors import ProblemError, not_found
from ..schemas import Strict, normalise_email
from .auth import check_zone

router = APIRouter(prefix="/users", tags=["Team"])


class UserCreate(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    email: EmailStr
    password: Annotated[str, Field(min_length=1, max_length=200)]
    """A starting password to pass on to them; they can change it after logging in."""
    role: Literal["owner", "manager", "user"] = "user"
    time_zone: Annotated[str, Field(max_length=64)] | None = None


class UserUpdate(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    role: Literal["owner", "manager", "user"] | None = None
    active: bool | None = None
    class_emails: bool | None = None
    """Email them when a class of theirs changes."""
    weekly_email: bool | None = None
    """Email them next week's classes on Sunday afternoon."""


def _row(conn: sqlite3.Connection, user_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        raise not_found("User", user_id)
    found: sqlite3.Row = row
    return found


def _owners_left(conn: sqlite3.Connection, without: str) -> int:
    count: int = conn.execute(
        "SELECT COUNT(*) FROM users WHERE role = 'owner' AND active = 1 AND id != ?", (without,)
    ).fetchone()[0]
    return count


@router.get("", summary="The team")
def list_users(conn: Db, person: UserPrincipal) -> dict[str, Any]:
    rows = conn.execute("SELECT * FROM users ORDER BY active DESC, name COLLATE NOCASE").fetchall()
    users = [people.public_user(r) for r in rows]
    if not person.is_owner:  # others see names and booking pages, not emails or sign-in details
        users = [{k: u[k] for k in ("id", "name", "slug", "time_zone", "role", "active")} for u in users]
    return {"data": users}


@router.post("", status_code=201, summary="Add someone")
def add_user(body: UserCreate, conn: Db, person: OwnerPrincipal) -> dict[str, Any]:
    from ..store import organisation

    email = normalise_email(body.email)
    problem = people.password_problem(body.password, email)
    if problem:
        raise ProblemError(422, "weak-password", "Choose a stronger password", problem)
    zone = check_zone(body.time_zone) if body.time_zone else organisation(conn)["time_zone"]
    try:
        with transaction(conn):
            user_id = people.create_user(
                conn, email=email, name=body.name, password=body.password, role=body.role, time_zone=zone
            )
            audit.record(conn, person.actor, "user.added", user_id, email=email, role=body.role)
    except sqlite3.IntegrityError:
        raise ProblemError(409, "email-exists", "Already on the team", f"{email} can already log in.") from None
    return people.public_user(_row(conn, user_id))


@router.patch("/{user_id}", summary="Change someone's name, role, or switch them off")
def update_user(user_id: str, body: UserUpdate, conn: Db, person: OwnerPrincipal) -> dict[str, Any]:
    row = _row(conn, user_id)
    losing_owner = row["role"] == "owner" and (body.role in ("manager", "user") or body.active is False)
    if losing_owner and _owners_left(conn, user_id) == 0:
        raise ProblemError(409, "last-owner", "There must be an owner", "Make someone else an owner first.")
    changes = body.model_dump(exclude_none=True)
    with transaction(conn):
        if "name" in changes:
            conn.execute("UPDATE users SET name = ? WHERE id = ?", (changes["name"], user_id))
        if "role" in changes:
            people.set_role(conn, user_id, changes["role"])
        for key in ("class_emails", "weekly_email"):
            if key in changes:
                conn.execute(f"UPDATE users SET {key} = ? WHERE id = ?", (int(changes[key]), user_id))
        if "active" in changes:
            conn.execute("UPDATE users SET active = ? WHERE id = ?", (int(changes["active"]), user_id))
            if not changes["active"]:
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        audit.record(conn, person.actor, "user.changed", user_id, **changes)
    return people.public_user(_row(conn, user_id))


@router.get("/{user_id}/calendar-link", summary="Someone's calendar link (owners and managers)")
def calendar_link(user_id: str, request: Request, conn: Db, account: Account, person: UserPrincipal) -> dict[str, Any]:
    """The private address of their calendar feed: their classes and bookings, kept up to date."""
    if not person.manages and person.id != user_id:
        raise ProblemError(403, "manager-only", "Only the owner or a manager can see someone's calendar link", None)
    return {"url": _link(conn, request, account, _row(conn, user_id))}


@router.post("/{user_id}/calendar-link/send", summary="Email someone their calendar link")
def send_calendar_link(
    user_id: str, request: Request, conn: Db, account: Account, person: UserPrincipal
) -> dict[str, Any]:
    """They open it on their phone and tap once: their classes appear in their calendar app."""
    from .. import mail, notify

    if not person.manages and person.id != user_id:
        raise ProblemError(403, "manager-only", "Only the owner or a manager can send someone's calendar link", None)
    row = _row(conn, user_id)
    settings = request.app.state.settings
    if not mail.configured(conn, settings):
        raise ProblemError(409, "no-email", "Email isn't set up", "Set up sending in Settings > Email first.")
    url = _link(conn, request, account, row)
    notify.send_calendar_link(conn, settings, account, row, url)
    with transaction(conn):
        audit.record(conn, person.actor, "user.calendar_sent", user_id)
    return {"url": url, "sent_to": row["email"]}


def _link(conn: sqlite3.Connection, request: Request, account: str, row: sqlite3.Row) -> str:
    import secrets

    token = row["feed_token"]
    if not token:
        token = secrets.token_urlsafe(24)
        with transaction(conn):
            conn.execute("UPDATE users SET feed_token = ? WHERE id = ?", (token, row["id"]))
    return f"{request.app.state.settings.public_url(account)}/api/v1/feeds/{token}.ics"


@router.delete("/{user_id}", status_code=204, summary="Remove someone")
def remove_user(user_id: str, conn: Db, person: OwnerPrincipal) -> Response:
    """Only possible while they have no bookings; otherwise switch them off (PATCH active=false)
    so their appointment history stays with the account."""
    row = _row(conn, user_id)
    if user_id == person.id:
        raise ProblemError(409, "cant-remove-self", "Can't remove yourself", "Ask another owner to remove you.")
    if row["role"] == "owner" and _owners_left(conn, user_id) == 0:
        raise ProblemError(409, "last-owner", "There must be an owner", None)
    has_bookings = (
        conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bookings'").fetchone()
        and conn.execute("SELECT 1 FROM bookings WHERE user_id = ? LIMIT 1", (user_id,)).fetchone()
    ) or (
        conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='group_sessions'").fetchone()
        and conn.execute("SELECT 1 FROM group_sessions WHERE user_id = ? LIMIT 1", (user_id,)).fetchone()
    )
    if has_bookings:
        raise ProblemError(
            409, "has-bookings", "They have bookings", "Switch them off instead, so their history is kept."
        )
    with transaction(conn):
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        audit.record(conn, person.actor, "user.removed", user_id, email=row["email"])
    return Response(status_code=204)
