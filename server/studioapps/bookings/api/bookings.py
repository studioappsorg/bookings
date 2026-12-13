"""
Bookings ·
server/studioapps/bookings/api/bookings.py

/api/v1/bookings: the team's side.

Everyone sees and manages their own bookings; the owner sees and manages everyone's. Staff can
book outside the published times (`force`), but never on top of another booking.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query, Request
from pydantic import EmailStr, Field

from .. import audit, availability, bookings, credits, engine, search, sessions
from ..db import now, parse_utc, transaction, utc_text
from ..deps import Db, Person, UserPrincipal
from ..errors import ProblemError
from ..schemas import Strict
from .auth import check_zone

router = APIRouter(prefix="/bookings", tags=["Bookings"])

Status = Literal["pending", "confirmed", "cancelled", "declined", "no_show"]


def _visible(conn: sqlite3.Connection, person: Person, booking_id: str, *, change: bool = True) -> sqlite3.Row:
    """The booking, if this person may see it (or, with `change`, change it): their own, or anyone's
    for the owner and managers; the team see everyone's when the team calendar is on."""
    row = bookings.get(conn, booking_id)
    if row["user_id"] != person.id and not (person.manages or (not change and person.sees_team)):
        raise ProblemError(404, "not-found", "Booking not found", None)
    return row


@router.get("", summary="Bookings, by time")
def list_bookings(
    conn: Db,
    person: UserPrincipal,
    start: datetime | None = None,
    end: datetime | None = None,
    user_id: str | None = None,
    status: Annotated[list[Status] | None, Query()] = None,
    customer_id: str | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    order: Literal["asc", "desc"] = "asc",
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
    places: bool = False,
) -> dict[str, Any]:
    """Bookings starting between `start` and `end` (UTC, defaults to the next 30 days). Owners
    see everyone's unless `user_id` is given, as do managers, and the team when the team calendar is
    on; otherwise people see their own. Places in group sessions are
    left out (see /sessions) unless `places` is set or a customer's bookings are asked for."""
    where, args = [], []
    if not places and not customer_id:
        where.append("b.session_id IS NULL")
    if start or not customer_id:
        where.append("b.end_utc > ?")
        args.append(utc_text(start or datetime.now(UTC)))
    if end or not customer_id:
        where.append("b.start_utc < ?")
        args.append(utc_text(end or (start or datetime.now(UTC)) + timedelta(days=30)))
    if not person.sees_team:
        where.append("b.user_id = ?")
        args.append(person.id)
    elif user_id:
        where.append("b.user_id = ?")
        args.append(user_id)
    if status:
        where.append(f"b.status IN ({', '.join('?' for _ in status)})")
        args.extend(status)
    if customer_id:
        where.append("b.customer_id = ?")
        args.append(customer_id)
    if q:
        where.append(search.BOOKING_MATCH)  # as StudioHub's search everywhere matches
        args.extend(search.pattern(q))
    sql = bookings.LIST_SQL + (" WHERE " + " AND ".join(where) if where else "")
    sql += f" ORDER BY b.start_utc {'DESC' if order == 'desc' else 'ASC'} LIMIT ?"
    rows = conn.execute(sql, [*args, limit]).fetchall()
    return {"data": [bookings.serialise(r) for r in rows]}


@router.get("/pending", summary="Bookings waiting for approval")
def pending(conn: Db, person: UserPrincipal) -> dict[str, Any]:
    sql = bookings.LIST_SQL + " WHERE b.status = 'pending'"
    args: list[Any] = []
    if not person.manages:
        sql += " AND b.user_id = ?"
        args.append(person.id)
    rows = conn.execute(sql + " ORDER BY b.start_utc", args).fetchall()
    return {"data": [bookings.serialise(r) for r in rows]}


@router.get("/free", summary="Who's free on a day: each person's free times for what they offer")
def who_is_free(conn: Db, person: UserPrincipal, day: date) -> dict[str, Any]:
    """For someone taking a call: everyone on the team who can be booked (the team calendar on, or
    the owner or a manager), and for each of their appointment types the free start times on
    `day`, in their own time zone. `can_book` says whether this person may book it for a customer."""
    sql = (
        "SELECT t.*, u.name AS user_name FROM booking_types t JOIN users u ON u.id = t.user_id"
        " WHERE t.active = 1 AND t.kind = 'appointment' AND u.active = 1"
    )
    args: list[Any] = []
    if not person.sees_team:
        sql += " AND t.user_id = ?"
        args.append(person.id)
    moment = datetime.now(UTC)
    found: dict[str, dict[str, Any]] = {}
    for kind in conn.execute(sql + " ORDER BY u.name COLLATE NOCASE, t.position, t.created_at", args).fetchall():
        user = conn.execute("SELECT * FROM users WHERE id = ?", (kind["user_id"],)).fetchone()
        zone = ZoneInfo(user["time_zone"])
        lo = datetime.combine(day, datetime.min.time(), zone)
        times = availability.free_times(conn, kind, user, lo, lo + timedelta(days=1), moment)
        entry = found.setdefault(user["id"], {
            "user_id": user["id"], "name": user["name"], "time_zone": user["time_zone"],
            "can_book": user["id"] == person.id or person.manages, "types": [],
        })  # fmt: skip
        entry["types"].append({
            "id": kind["id"], "name": kind["name"], "duration": kind["duration"],
            "times": [utc_text(t) for t in times],
        })  # fmt: skip
    return {"day": day.isoformat(), "people": list(found.values())}


@router.get("/{booking_id}", summary="A booking")
def read_booking(booking_id: str, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    row = _visible(conn, person, booking_id, change=False)
    detail = bookings.detail(conn, booking_id)
    detail["can_change"] = row["user_id"] == person.id or person.manages
    detail["history"] = audit.recent(conn, target=booking_id, limit=50)
    return detail


class CustomerIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    email: EmailStr
    phone: Annotated[str, Field(max_length=40)] = ""
    time_zone: Annotated[str, Field(max_length=64)] = ""


class StaffBookIn(Strict):
    type_id: str
    start: datetime
    duration: int | None = None
    customer: CustomerIn
    answers: dict[str, Any] = {}
    location: Annotated[str, Field(max_length=500)] = ""
    staff_notes: Annotated[str, Field(max_length=5000)] = ""
    force: bool = False
    """Book even outside the published times (it still can't overlap another booking)."""
    notify: bool = True
    """Email the customer their confirmation."""


@router.post("", status_code=201, summary="Book for a customer")
def staff_book(body: StaffBookIn, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    kind = conn.execute("SELECT user_id FROM booking_types WHERE id = ?", (body.type_id,)).fetchone()
    if kind is None:
        raise ProblemError(422, "unknown-type", "Choose a booking type", None)
    if kind["user_id"] != person.id and not person.manages:
        raise ProblemError(403, "manager-only", "Only the owner or a manager can book for someone else", None)
    if body.start.tzinfo is None:
        raise ProblemError(422, "bad-start", "The start time needs its time zone", None)
    zone = check_zone(body.customer.time_zone) if body.customer.time_zone else ""
    booking_id = bookings.create(
        conn,
        bookings.NewBooking(
            type_id=body.type_id,
            start=body.start,
            duration=body.duration,
            customer=bookings.CustomerIn(body.customer.name, str(body.customer.email), body.customer.phone, zone),
            answers=body.answers,
            customer_tz=zone or "UTC",
            actor=person.actor,
            check_free=not body.force,
            staff_notes=body.staff_notes,
            notify_customer=body.notify,
            location_value=body.location,
        ),
    )
    if zone == "":
        # No zone given: show the customer times in the zone of the person they're booked with.
        with transaction(conn):
            conn.execute(
                "UPDATE bookings SET customer_tz = (SELECT time_zone FROM users WHERE users.id = bookings.user_id)"
                " WHERE id = ?",
                (booking_id,),
            )
    return bookings.detail(conn, booking_id)


class MoveIn(Strict):
    start: datetime
    user_id: str | None = None
    force: bool = False
    notify: bool = True


@router.post("/{booking_id}/reschedule", summary="Move a booking (and optionally to someone else)")
def staff_reschedule(booking_id: str, body: MoveIn, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    _visible(conn, person, booking_id)
    if body.user_id and body.user_id != person.id and not person.manages:
        raise ProblemError(403, "owner-only", "Only the owner can move bookings between people", None)
    bookings.reschedule(
        conn, booking_id, body.start, actor=person.actor, check_free=not body.force, user_id=body.user_id,
        notify_customer=body.notify,
    )  # fmt: skip
    return bookings.detail(conn, booking_id)


class ReasonIn(Strict):
    reason: Annotated[str, Field(max_length=500)] = ""
    notify: bool = True
    give_back: bool = True
    """A place in a class that needs a pack: give its classes back (False: it uses them, as a late
    cancel would)."""


@router.post("/{booking_id}/cancel", summary="Cancel a booking")
def staff_cancel(booking_id: str, body: ReasonIn, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    _visible(conn, person, booking_id)
    bookings.cancel(
        conn, booking_id, actor=person.actor, reason=body.reason, notify_customer=body.notify, give_back=body.give_back
    )  # fmt: skip
    credits.settle_now(conn, request, booking_id)
    return bookings.detail(conn, booking_id)


@router.post("/{booking_id}/approve", summary="Approve a booking request")
def approve(booking_id: str, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    _visible(conn, person, booking_id)
    bookings.decide(conn, booking_id, True, actor=person.actor)
    return bookings.detail(conn, booking_id)


@router.post("/{booking_id}/decline", summary="Decline a booking request")
def decline(booking_id: str, body: ReasonIn, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    _visible(conn, person, booking_id)
    bookings.decide(conn, booking_id, False, actor=person.actor, reason=body.reason)
    return bookings.detail(conn, booking_id)


class NoShowIn(Strict):
    no_show: bool = True


@router.post("/{booking_id}/no-show", summary="Mark that the customer didn't come (or undo it)")
def no_show(booking_id: str, body: NoShowIn, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    _visible(conn, person, booking_id)
    bookings.mark_no_show(conn, booking_id, actor=person.actor, no_show=body.no_show)
    credits.settle_now(conn, request, booking_id)
    return bookings.detail(conn, booking_id)


class NotesIn(Strict):
    staff_notes: Annotated[str, Field(max_length=5000)]


@router.patch("/{booking_id}", summary="Change the team's notes on a booking")
def notes(booking_id: str, body: NotesIn, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    _visible(conn, person, booking_id)
    with transaction(conn):
        conn.execute(
            "UPDATE bookings SET staff_notes = ?, updated_at = ? WHERE id = ?", (body.staff_notes, now(), booking_id)
        )
        audit.record(conn, person.actor, "booking.notes", booking_id)
    return bookings.detail(conn, booking_id)


@router.get("/{booking_id}/slots", summary="Free times to move a booking to")
def move_slots(
    booking_id: str,
    conn: Db,
    person: UserPrincipal,
    start: date,
    days: Annotated[int, Query(ge=1, le=42)] = 14,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Grouped by date in the zone of whoever it's with."""
    booking = _visible(conn, person, booking_id)
    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id or booking["user_id"],)).fetchone()
    kind = conn.execute("SELECT * FROM booking_types WHERE id = ?", (booking["type_id"],)).fetchone()
    if kind is None or user is None:
        return {"time_zone": "UTC", "days": {}}
    zone = ZoneInfo(user["time_zone"])
    lo = datetime.combine(start, datetime.min.time(), zone)
    length = int((parse_utc(booking["end_utc"]) - parse_utc(booking["start_utc"])).total_seconds() // 60)
    found = availability.free_times(
        conn, kind, user, lo, lo + timedelta(days=days), datetime.now(UTC), duration=length, exclude=booking_id
    )
    grouped = engine.group_by_date(found, user["time_zone"])
    return {"time_zone": user["time_zone"], "days": {d: [utc_text(s) for s in v] for d, v in grouped.items()}}


@router.get("/types/{type_id}/slots", summary="Free times for a booking type (for booking on a customer's behalf)")
def type_slots(
    type_id: str, conn: Db, person: UserPrincipal, start: date, days: Annotated[int, Query(ge=1, le=42)] = 14
) -> dict[str, Any]:
    kind = conn.execute("SELECT * FROM booking_types WHERE id = ?", (type_id,)).fetchone()
    if kind is None or (kind["user_id"] != person.id and not person.sees_team):
        raise ProblemError(404, "not-found", "Booking type not found", None)
    user = conn.execute("SELECT * FROM users WHERE id = ?", (kind["user_id"],)).fetchone()
    zone = ZoneInfo(user["time_zone"])
    lo = datetime.combine(start, datetime.min.time(), zone)
    found = availability.free_times(conn, kind, user, lo, lo + timedelta(days=days), datetime.now(UTC))
    grouped = engine.group_by_date(found, user["time_zone"])
    return {"time_zone": user["time_zone"], "days": {d: [utc_text(s) for s in v] for d, v in grouped.items()}}


class ReassignIn(Strict):
    from_user: str
    to_user: str


def _is_place(conn: sqlite3.Connection, booking_id: str) -> bool:
    row = conn.execute("SELECT session_id FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    return bool(row and row["session_id"])


@router.post("/reassign", summary="Move someone's upcoming bookings to someone else")
def reassign(body: ReassignIn, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    """For when someone leaves. Each booking keeps its time; any that would overlap one of the
    new person's bookings are left where they are and listed in `not_moved`."""
    if not person.manages:
        raise ProblemError(403, "manager-only", "Only the owner or a manager can move bookings between people", None)
    target = conn.execute("SELECT * FROM users WHERE id = ? AND active = 1", (body.to_user,)).fetchone()
    if target is None:
        raise ProblemError(422, "unknown-user", "Choose someone on the team who's switched on", None)
    upcoming = conn.execute(
        "SELECT id, start_utc FROM bookings WHERE user_id = ? AND status IN ('pending', 'confirmed') AND start_utc > ?"
        " ORDER BY start_utc",
        (body.from_user, utc_text(datetime.now(UTC))),
    ).fetchall()
    moved, not_moved = [], []
    for found in conn.execute(
        "SELECT id FROM group_sessions WHERE user_id = ? AND status = 'scheduled' AND start_utc > ? ORDER BY start_utc",
        (body.from_user, utc_text(datetime.now(UTC))),
    ).fetchall():
        try:
            sessions.change(conn, found["id"], sessions.SessionChange(user_id=body.to_user, actor=person.actor))
            moved.append(found["id"])
        except ProblemError:
            not_moved.append(found["id"])
    upcoming = [row for row in upcoming if not _is_place(conn, row["id"])]
    for row in upcoming:
        try:
            bookings.reschedule(
                conn, row["id"], parse_utc(row["start_utc"]), actor=person.actor, check_free=False, user_id=body.to_user
            )
            moved.append(row["id"])
        except ProblemError:
            not_moved.append(row["id"])
    return {"moved": moved, "not_moved": not_moved}
