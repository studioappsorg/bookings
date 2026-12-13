"""
Bookings ·
server/studioapps/bookings/sessions.py

Group bookings: sessions and the places in them.

A session is one group (a class, workshop or tour) on one date, with its team member, room and
number of places. A place is a row in `bookings` with the session's id, its times and its team
member copied from the session, so emails, calendar files, reminders and webhooks treat it like
any booking. When a session moves or changes hands, its places move with it.

The rule that matters most: a session never has more places taken than it has, unless staff
chose to go over. As with appointments, every change runs in one write transaction started with
BEGIN IMMEDIATE, the count is checked inside it, and a trigger (migration 009) is the safety net.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from . import audit, bookings, credits, events, instructors, waitlist
from .db import now, parse_utc, transaction, utc_text
from .errors import ProblemError, not_found
from .ids import new_id

HOLDS_PLACE = "status NOT IN ('cancelled', 'declined')"
"""Places in these statuses are taken (the same rule as the capacity trigger)."""


def session_full() -> ProblemError:
    return ProblemError(409, "session-full", "That session is full", "Nobody was added.")


def _clash(error: sqlite3.IntegrityError) -> ProblemError:
    text = str(error)
    if "room is in use" in text:
        return ProblemError(409, "room-in-use", "The room is already in use then", "Choose another room or time.")
    if "overlaps" in text:
        return ProblemError(
            409, "time-taken", "They're already booked then", "Choose another time, or someone else to run it."
        )
    if "session is full" in text:
        return session_full()
    raise error


def _group_type(conn: sqlite3.Connection, type_id: str) -> sqlite3.Row:
    kind = conn.execute("SELECT * FROM booking_types WHERE id = ?", (type_id,)).fetchone()
    if kind is None:
        raise ProblemError(422, "unknown-type", "Choose a group", None)
    if kind["kind"] != "group":
        raise ProblemError(422, "not-a-group", "That booking type is for one-to-one appointments", None)
    found: sqlite3.Row = kind
    return found


def _active_user(conn: sqlite3.Connection, user_id: str) -> sqlite3.Row:
    user = conn.execute("SELECT * FROM users WHERE id = ? AND active = 1", (user_id,)).fetchone()
    if user is None:
        raise ProblemError(422, "unknown-user", "Choose someone on the team who's switched on", None)
    found: sqlite3.Row = user
    return found


def _room(conn: sqlite3.Connection, room_id: str | None) -> sqlite3.Row | None:
    if not room_id:
        return None
    room = conn.execute("SELECT * FROM rooms WHERE id = ? AND active = 1", (room_id,)).fetchone()
    if room is None:
        raise ProblemError(422, "unknown-room", "Choose a room that's in use", None)
    found: sqlite3.Row = room
    return found


def _check_room_fits(room: sqlite3.Row | None, capacity: int) -> None:
    if room is not None and capacity > room["capacity"]:
        raise ProblemError(
            422, "room-too-small", f"{room['name']} holds {room['capacity']}", "Choose fewer places or a bigger room."
        )


def get(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM group_sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None:
        raise not_found("Session", session_id)
    found: sqlite3.Row = row
    return found


def taken(conn: sqlite3.Connection, session_id: str) -> int:
    return int(
        conn.execute(f"SELECT COUNT(*) FROM bookings WHERE session_id = ? AND {HOLDS_PLACE}", (session_id,)).fetchone()[
            0
        ]
    )


@dataclass(slots=True)
class NewSession:
    type_id: str
    start: datetime
    user_id: str | None = None
    """Who runs it; the group's own team member if not given."""
    room_id: str | None = None
    capacity: int | None = None
    """Places; the group's number if not given, but never more than the room holds."""
    note: str = ""
    actor: str = ""
    timetable_id: str | None = None
    occurs_on: str | None = None
    """Made from the timetable: its row, and the date (in the business's zone) it was made for."""


def create(conn: sqlite3.Connection, request: NewSession) -> str:
    start = request.start.astimezone(UTC).replace(microsecond=0)
    try:
        with transaction(conn):
            kind = _group_type(conn, request.type_id)
            user = _active_user(conn, request.user_id or kind["user_id"])
            room = _room(conn, request.room_id)
            capacity = request.capacity or (min(kind["capacity"], room["capacity"]) if room else kind["capacity"])
            _check_room_fits(room, capacity)
            session_id = new_id("session")
            stamp = now()
            conn.execute(
                "INSERT INTO group_sessions (id, type_id, user_id, room_id, title, start_utc, end_utc, capacity,"
                " location_kind, location_value, note, created_by, timetable_id, occurs_on, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    session_id,
                    kind["id"],
                    user["id"],
                    room["id"] if room else None,
                    kind["name"],
                    utc_text(start),
                    utc_text(start + timedelta(minutes=kind["duration"])),
                    capacity,
                    kind["location_kind"],
                    bookings.location_for(conn, kind, None),
                    request.note.strip()[:2000],
                    request.actor,
                    request.timetable_id,
                    request.occurs_on,
                    stamp,
                    stamp,
                ),
            )
            audit.record(
                conn, request.actor, "session.created", session_id,
                start=utc_text(start), user=user["id"], room=room["id"] if room else None, capacity=capacity,
            )  # fmt: skip
    except sqlite3.IntegrityError as error:
        raise _clash(error) from None
    return session_id


@dataclass(slots=True)
class SessionChange:
    start: datetime | None = None
    user_id: str | None = None
    room_id: str | None = None
    clear_room: bool = False
    capacity: int | None = None
    note: str | None = None
    notify: bool = True
    """Email the people booked when the time changes."""
    actor: str = ""


def change(conn: sqlite3.Connection, session_id: str, request: SessionChange) -> dict[str, Any]:
    """Change one session: its time, who runs it, its room or its places. Its places move with
    it. Returns `over`: how many more are booked than it now has places for (staff decide)."""
    try:
        with transaction(conn):
            session = get(conn, session_id)
            if session["status"] != "scheduled":
                raise ProblemError(409, "cancelled", "This session was cancelled", None)
            start = parse_utc(session["start_utc"])
            length = parse_utc(session["end_utc"]) - start
            if request.start is not None:
                start = request.start.astimezone(UTC).replace(microsecond=0)
            user_id = session["user_id"]
            if request.user_id and request.user_id != user_id:
                user_id = _active_user(conn, request.user_id)["id"]
            room_id = None if request.clear_room else (request.room_id or session["room_id"])
            room = _room(conn, room_id) if room_id != session["room_id"] else None
            capacity = request.capacity or session["capacity"]
            if room is None and room_id:
                room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
            _check_room_fits(room, capacity)
            moved = utc_text(start) != session["start_utc"]
            conn.execute(
                "UPDATE group_sessions SET start_utc = ?, end_utc = ?, user_id = ?, room_id = ?, capacity = ?,"
                " note = ?, sequence = sequence + ?, changed = changed OR ?, updated_at = ? WHERE id = ?",
                (
                    utc_text(start),
                    utc_text(start + length),
                    user_id,
                    room_id,
                    capacity,
                    session["note"] if request.note is None else request.note.strip()[:2000],
                    int(moved or user_id != session["user_id"]),
                    int(
                        moved
                        or user_id != session["user_id"]
                        or room_id != session["room_id"]
                        or capacity != session["capacity"]
                    ),
                    now(),
                    session_id,
                ),
            )
            places = conn.execute(
                f"SELECT id FROM bookings WHERE session_id = ? AND {HOLDS_PLACE}", (session_id,)
            ).fetchall()
            if moved or user_id != session["user_id"]:
                conn.execute(
                    "UPDATE bookings SET start_utc = ?, end_utc = ?, user_id = ?,"
                    " sequence = sequence + 1, updated_at = ? WHERE session_id = ?",
                    (utc_text(start), utc_text(start + length), user_id, now(), session_id),
                )
            changes = {
                k: v
                for k, v in {
                    "start": utc_text(start) if moved else None,
                    "user": user_id if user_id != session["user_id"] else None,
                    "room": room_id if room_id != session["room_id"] else None,
                    "capacity": capacity if capacity != session["capacity"] else None,
                }.items()
                if v is not None
            }
            audit.record(conn, request.actor, "session.changed", session_id, **changes)
            # A new time is a move; a new person running it (cover) gets its own email.
            what: events.Event | None = (
                "rescheduled" if moved else "teacher_changed" if user_id != session["user_id"] else None
            )
            if what:
                for place in places:
                    events.booking_changed(conn, place["id"], what, by=request.actor, notify_customer=request.notify)
            if user_id != session["user_id"]:
                instructors.tell(conn, session_id, "cover", actor=request.actor, old_user=session["user_id"])
            elif moved:
                instructors.tell(conn, session_id, "moved", actor=request.actor)
            return {"over": max(0, len(places) - capacity)}
    except sqlite3.IntegrityError as error:
        raise _clash(error) from None


def cancel(conn: sqlite3.Connection, session_id: str, *, actor: str, reason: str = "", notify: bool = True) -> int:
    """Cancel a session and every place in it. Returns how many places were cancelled."""
    with transaction(conn):
        session = get(conn, session_id)
        if session["status"] != "scheduled":
            raise ProblemError(409, "cancelled", "This session was already cancelled", None)
        reason = reason.strip()[:500]
        conn.execute(
            "UPDATE group_sessions SET status = 'cancelled', cancel_reason = ?, sequence = sequence + 1, updated_at = ?"
            " WHERE id = ?",
            (reason, now(), session_id),
        )
        places = conn.execute(
            f"SELECT id FROM bookings WHERE session_id = ? AND {HOLDS_PLACE}", (session_id,)
        ).fetchall()
        waitlist.close(conn, session_id)
        for place in places:
            credits.decide(conn, place["id"], "return")
            conn.execute(
                "UPDATE bookings SET status = 'cancelled', cancel_reason = ?, cancelled_by = ?,"
                " sequence = sequence + 1, updated_at = ? WHERE id = ?",
                (reason, actor, now(), place["id"]),
            )
            events.booking_changed(conn, place["id"], "cancelled", by=actor, notify_customer=notify)
        instructors.tell(conn, session_id, "cancelled", actor=actor)
        audit.record(conn, actor, "session.cancelled", session_id, reason=reason, places=len(places))
    return len(places)


@dataclass(slots=True)
class NewPlace:
    session_id: str
    customer: bookings.CustomerIn
    answers: dict[str, Any] = field(default_factory=dict)
    customer_tz: str = "UTC"
    actor: str = "customer"
    over: bool = False
    """Staff only: add them even if the session is full."""
    staff_notes: str = ""
    newsletter: bool = False
    notify_customer: bool = True
    booking_id: str = ""
    """Set when classes were held for it first, with this as their ref."""
    credit: str = ""
    """'held' (classes held in Members under `credit_ref`) or 'waived' (staff: no class used)."""
    credit_ref: str = ""
    credit_count: int = 0
    offer_id: str = ""
    """Accepting a waiting-list offer: its kept place is theirs."""


def add_place(conn: sqlite3.Connection, request: NewPlace, moment: datetime | None = None) -> str:
    """Give someone a place, or raise ProblemError (409 session-full)."""
    moment = moment or datetime.now(UTC)
    try:
        with transaction(conn):
            session = get(conn, request.session_id)
            if session["status"] != "scheduled":
                raise ProblemError(409, "cancelled", "This session was cancelled", None)
            if parse_utc(session["end_utc"]) <= moment:
                raise ProblemError(409, "finished", "This session has finished", None)
            kind = conn.execute("SELECT * FROM booking_types WHERE id = ?", (session["type_id"],)).fetchone()
            customer = request.actor in ("customer", "member")
            if customer and (kind is None or not kind["active"]):
                raise ProblemError(410, "not-bookable", "This can't be booked at the moment", None)
            if customer and kind is not None:
                ahead = parse_utc(session["start_utc"]) - moment
                if ahead < timedelta(minutes=kind["min_notice"]):
                    raise ProblemError(409, "too-late", "Booking for this session has closed", None)
                if ahead > timedelta(days=kind["max_days_ahead"]):
                    raise ProblemError(409, "too-early", "This session isn't open for booking yet", None)
            over = bool(request.over) and not customer
            if request.offer_id:
                waitlist.check_offer(waitlist.get(conn, request.offer_id), moment)
            count = taken(conn, session["id"])
            if (
                count + waitlist.offers(conn, session["id"], besides=request.offer_id) >= session["capacity"]
                and not over
            ):
                raise session_full()
            answers = bookings.check_answers(kind, request.answers, strict=customer) if kind is not None else []
            customer_id = bookings.upsert_customer(conn, request.customer)
            if conn.execute(
                f"SELECT 1 FROM bookings WHERE session_id = ? AND customer_id = ? AND {HOLDS_PLACE}",
                (session["id"], customer_id),
            ).fetchone():
                raise ProblemError(
                    409, "already-booked", f"{request.customer.name.strip()} already has a place in this session", None
                )
            booking_id = request.booking_id or new_id("booking")
            stamp = now()
            conn.execute(
                "INSERT INTO bookings (id, type_id, user_id, customer_id, session_id, title, start_utc, end_utc,"
                " status, location_kind, location_value, customer_tz, answers, staff_notes, manage_token,"
                " created_by, newsletter, over, credit, credit_ref, credit_count, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'confirmed', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    booking_id,
                    session["type_id"],
                    session["user_id"],
                    customer_id,
                    session["id"],
                    session["title"],
                    session["start_utc"],
                    session["end_utc"],
                    session["location_kind"],
                    session["location_value"],
                    request.customer_tz,
                    json.dumps(answers),
                    request.staff_notes,
                    bookings.manage_token(),
                    request.actor,
                    int(request.newsletter and kind is not None and bool(kind["newsletter"])),
                    int(over and count >= session["capacity"]),
                    request.credit,
                    request.credit_ref,
                    request.credit_count,
                    stamp,
                    stamp,
                ),
            )
            if request.offer_id:
                waitlist.booked(conn, request.offer_id, booking_id)
            audit.record(
                conn, request.actor, "booking.created", booking_id,
                session=session["id"], customer=customer_id, over=over and count >= session["capacity"],
            )  # fmt: skip
            events.booking_changed(
                conn, booking_id, "created", by=request.actor, notify_customer=request.notify_customer
            )  # fmt: skip
    except sqlite3.IntegrityError as error:
        raise _clash(error) from None
    return booking_id


# --------------------------------------------------------------------------- reading

SESSION_SQL = (
    "SELECT s.*, u.name AS user_name, t.colour AS colour, t.slug AS type_slug, r.name AS room_name,"
    f" (SELECT COUNT(*) FROM bookings b WHERE b.session_id = s.id AND b.{HOLDS_PLACE}) AS booked,"
    " (SELECT COUNT(*) FROM waitlist w WHERE w.session_id = s.id AND w.status = 'offered') AS kept,"
    # Whoever runs it is away (leave, a holiday or a block) or switched off: someone needs to cover.
    " (u.active = 0 OR EXISTS (SELECT 1 FROM blocks k WHERE k.user_id = s.user_id"
    "   AND k.start_utc < s.end_utc AND k.end_utc > s.start_utc)) AS needs_cover"
    " FROM group_sessions s JOIN users u ON u.id = s.user_id"
    " LEFT JOIN booking_types t ON t.id = s.type_id LEFT JOIN rooms r ON r.id = s.room_id"
)


def serialise(row: sqlite3.Row) -> dict[str, Any]:
    out = {
        k: row[k]
        for k in (
            "id", "type_id", "user_id", "room_id", "title", "start_utc", "end_utc", "capacity", "status",
            "location_kind", "location_value", "note", "cancel_reason", "created_by", "created_at", "updated_at",
            "timetable_id", "occurs_on",
        )
    }  # fmt: skip
    out["changed"] = bool(row["changed"])
    keys = row.keys()
    for extra in ("user_name", "colour", "type_slug", "room_name", "booked"):
        if extra in keys:
            out[extra] = row[extra]
    if "needs_cover" in keys:
        out["needs_cover"] = bool(row["needs_cover"]) and row["status"] == "scheduled"
    if "booked" in out:
        kept = int(row["kept"]) if "kept" in keys else 0
        out["kept"] = kept  # places kept for people offered them from the waiting list
        out["places_left"] = max(0, out["capacity"] - out["booked"] - kept)
    return out


def listing(
    conn: sqlite3.Connection,
    start: datetime,
    end: datetime,
    *,
    user_id: str | None = None,
    type_id: str | None = None,
    include_cancelled: bool = False,
) -> list[dict[str, Any]]:
    where, args = ["s.end_utc > ?", "s.start_utc < ?"], [utc_text(start), utc_text(end)]
    if user_id:
        where.append("s.user_id = ?")
        args.append(user_id)
    if type_id:
        where.append("s.type_id = ?")
        args.append(type_id)
    if not include_cancelled:
        where.append("s.status = 'scheduled'")
    rows = conn.execute(SESSION_SQL + " WHERE " + " AND ".join(where) + " ORDER BY s.start_utc", args).fetchall()
    return [serialise(r) for r in rows]


def detail(conn: sqlite3.Connection, session_id: str) -> dict[str, Any]:
    row = conn.execute(SESSION_SQL + " WHERE s.id = ?", (session_id,)).fetchone()
    if row is None:
        raise not_found("Session", session_id)
    out = serialise(row)
    places = conn.execute(
        bookings.LIST_SQL + " WHERE b.session_id = ? ORDER BY b.status IN ('cancelled', 'declined'), b.created_at",
        (session_id,),
    ).fetchall()
    out["places"] = [bookings.serialise(p) for p in places]
    out["waitlist"] = waitlist.of_session(conn, session_id)
    return out
