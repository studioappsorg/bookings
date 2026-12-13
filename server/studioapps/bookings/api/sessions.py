"""
Bookings ·
server/studioapps/bookings/api/sessions.py

/api/v1/sessions: group sessions and the places in them, the team's side.

Everyone sees and manages the sessions they run; the owner sees and manages everyone's. Staff
can add someone past a session's limit (`over`), never by accident.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Request
from pydantic import Field

from .. import audit, bookings, credits, sessions, waitlist
from ..deps import Db, Person, UserPrincipal
from ..errors import ProblemError
from ..schemas import Strict
from .auth import check_zone
from .bookings import CustomerIn

router = APIRouter(prefix="/sessions", tags=["Group sessions"])


def _visible(conn: sqlite3.Connection, person: Person, session_id: str, *, change: bool = True) -> sqlite3.Row:
    """As bookings: your own, anyone's for the owner and managers, and for the team to see when the
    team calendar is on."""
    row = sessions.get(conn, session_id)
    if row["user_id"] != person.id and not (person.manages or (not change and person.sees_team)):
        raise ProblemError(404, "not-found", "Session not found", None)
    return row


def _aware(moment: datetime, what: str = "start") -> datetime:
    if moment.tzinfo is None:
        raise ProblemError(422, f"bad-{what}", "The time needs its time zone", None)
    return moment


@router.get("", summary="Group sessions, by time")
def list_sessions(
    conn: Db,
    person: UserPrincipal,
    start: datetime | None = None,
    end: datetime | None = None,
    user_id: str | None = None,
    type_id: str | None = None,
    include_cancelled: bool = False,
) -> dict[str, Any]:
    """Sessions between `start` and `end` (UTC, defaults to the next 30 days), with how many
    places are taken. Everyone's unless `user_id` is given, for those who see the team; otherwise
    your own."""
    first = start or datetime.now(UTC)
    last = end or first + timedelta(days=30)
    who = user_id if person.sees_team else person.id
    found = sessions.listing(conn, first, last, user_id=who, type_id=type_id, include_cancelled=include_cancelled)
    return {"data": found}


class SessionIn(Strict):
    type_id: str
    start: datetime
    user_id: str | None = None
    room_id: str | None = None
    capacity: Annotated[int, Field(ge=1, le=1000)] | None = None
    note: Annotated[str, Field(max_length=2000)] = ""


@router.post("", status_code=201, summary="Add a session")
def add_session(body: SessionIn, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    kind = conn.execute("SELECT user_id FROM booking_types WHERE id = ?", (body.type_id,)).fetchone()
    if kind is None:
        raise ProblemError(422, "unknown-type", "Choose a group", None)
    runs = body.user_id or kind["user_id"]
    if not person.manages and (kind["user_id"] != person.id or runs != person.id):
        raise ProblemError(403, "owner-only", "Only the owner can add sessions for someone else", None)
    session_id = sessions.create(
        conn,
        sessions.NewSession(
            type_id=body.type_id,
            start=_aware(body.start),
            user_id=runs,
            room_id=body.room_id,
            capacity=body.capacity,
            note=body.note,
            actor=person.actor,
        ),
    )
    return sessions.detail(conn, session_id)


@router.get("/{session_id}", summary="A session, with its places")
def read_session(session_id: str, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    row = _visible(conn, person, session_id, change=False)
    out = sessions.detail(conn, session_id)
    out["can_change"] = row["user_id"] == person.id or person.manages
    out["history"] = audit.recent(conn, target=session_id, limit=50)
    return out


class SessionChangeIn(Strict):
    start: datetime | None = None
    user_id: str | None = None
    room_id: str | None = None
    """A room's id, or "" for no room."""
    capacity: Annotated[int, Field(ge=1, le=1000)] | None = None
    note: Annotated[str, Field(max_length=2000)] | None = None
    notify: bool = True
    """Email the people booked if the time changes."""


@router.patch("/{session_id}", summary="Change this session only")
def change_session(session_id: str, body: SessionChangeIn, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    """Its places move with it. `over` in the answer: how many more are booked than it now has
    places for."""
    _visible(conn, person, session_id)
    if body.user_id and body.user_id != person.id and not person.manages:
        raise ProblemError(403, "owner-only", "Only the owner can hand a session to someone else", None)
    result = sessions.change(
        conn,
        session_id,
        sessions.SessionChange(
            start=_aware(body.start) if body.start else None,
            user_id=body.user_id,
            room_id=body.room_id or None,
            clear_room=body.room_id == "",
            capacity=body.capacity,
            note=body.note,
            notify=body.notify,
            actor=person.actor,
        ),
    )
    return {**sessions.detail(conn, session_id), **result}


class CancelIn(Strict):
    reason: Annotated[str, Field(max_length=500)] = ""
    notify: bool = True


@router.post("/{session_id}/cancel", summary="Cancel the session and every place in it")
def cancel_session(
    session_id: str, body: CancelIn, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    _visible(conn, person, session_id)
    count = sessions.cancel(conn, session_id, actor=person.actor, reason=body.reason, notify=body.notify)
    settings, account = credits.account_of(request)
    if account:
        credits.settle(conn, settings, account)
    return {**sessions.detail(conn, session_id), "places_cancelled": count}


class PlaceIn(Strict):
    customer: CustomerIn
    answers: dict[str, Any] = {}
    staff_notes: Annotated[str, Field(max_length=5000)] = ""
    over: bool = False
    """Add them even though the session is full."""
    notify: bool = True
    """Email them their confirmation."""
    use_credit: bool = True
    """For a class that needs a pack: hold one of their classes. False books it without one."""


class WaitIn(Strict):
    customer: CustomerIn


@router.post("/{session_id}/waitlist", status_code=201, summary="Put someone on the waiting list")
def add_to_waitlist(session_id: str, body: WaitIn, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    """They're offered the next place that comes free, by email, like anyone on the list."""
    _visible(conn, person, session_id)
    zone = check_zone(body.customer.time_zone) if body.customer.time_zone else "UTC"
    entry = waitlist.join(
        conn, session_id,
        bookings.CustomerIn(body.customer.name, str(body.customer.email), body.customer.phone, zone),
        via="staff", tz=zone,
    )  # fmt: skip
    return waitlist.view(conn, entry)


@router.delete("/{session_id}/waitlist/{entry_id}", status_code=204, summary="Take someone off the waiting list")
def remove_from_waitlist(session_id: str, entry_id: str, conn: Db, person: UserPrincipal) -> None:
    _visible(conn, person, session_id)
    if waitlist.get(conn, entry_id)["session_id"] != session_id:
        raise ProblemError(404, "not-found", "They're not on this session's waiting list", None)
    waitlist.leave(conn, entry_id, person.actor)


@router.post("/{session_id}/places", status_code=201, summary="Give someone a place")
def add_place(session_id: str, body: PlaceIn, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    """Cancel a place, or mark a no-show, as for any booking (/bookings/{id}/...). For a class
    that needs a pack, 409 `no-credit` (with the packs that would do) when they have no classes
    left: book again with `use_credit: false` to give them the place anyway."""
    _visible(conn, person, session_id)
    zone = check_zone(body.customer.time_zone) if body.customer.time_zone else ""
    booking_id = credits.staff_place(
        conn,
        request,
        sessions.NewPlace(
            session_id=session_id,
            customer=bookings.CustomerIn(
                name=body.customer.name,
                email=str(body.customer.email),
                phone=body.customer.phone,
                time_zone=zone,
            ),
            answers=body.answers,
            customer_tz=zone or "UTC",
            actor=person.actor,
            over=body.over,
            staff_notes=body.staff_notes,
            notify_customer=body.notify,
        ),
        use_credit=body.use_credit,
    )
    return bookings.detail(conn, booking_id)
