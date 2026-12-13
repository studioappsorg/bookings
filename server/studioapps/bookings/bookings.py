"""
Bookings ·
server/studioapps/bookings/bookings.py

Making, moving and cancelling bookings.

The one rule that matters most: a time can never be booked twice. Every change here runs in a
single write transaction that starts with BEGIN IMMEDIATE, which takes SQLite's write lock
before anything is read. Inside it the time is checked again against everything already booked
(what a customer saw on the page may have been taken since), and only then written. Two
customers choosing the same time are therefore handled one after the other, and the second is
told it's gone. A trigger on the table (migration 003) refuses any overlapping booking, as a
safety net in case this code is ever wrong.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import json
import secrets
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from . import audit, availability, credits, events, store
from .db import now, parse_utc, transaction, utc_text
from .errors import ProblemError, not_found
from .ids import new_id

JITSI_DEFAULT = "https://meet.jit.si"


def slot_taken() -> ProblemError:
    return ProblemError(
        409, "slot-taken", "That time has just been taken", "Please choose another time. Nothing has been booked."
    )


@dataclass(slots=True)
class CustomerIn:
    name: str
    email: str
    phone: str = ""
    time_zone: str = ""


@dataclass(slots=True)
class NewBooking:
    type_id: str
    start: datetime
    customer: CustomerIn
    duration: int | None = None
    answers: dict[str, Any] = field(default_factory=dict)
    customer_tz: str = "UTC"
    actor: str = "customer"
    """'customer', a user id, or 'api:<key id>'."""
    check_free: bool = True
    """Staff may book outside the published times (never on top of another booking)."""
    staff_notes: str = ""
    newsletter: bool = False
    notify_customer: bool = True
    location_value: str | None = None
    """For 'ask' types: where the customer said (their phone number or address)."""


def manage_token() -> str:
    return secrets.token_urlsafe(24)


def upsert_customer(conn: sqlite3.Connection, details: CustomerIn) -> str:
    email = details.email.strip().lower()
    row = conn.execute("SELECT id FROM customers WHERE email = ?", (email,)).fetchone()
    stamp = now()
    if row:
        conn.execute(
            "UPDATE customers SET name = ?, phone = CASE WHEN ? != '' THEN ? ELSE phone END,"
            " time_zone = CASE WHEN ? != '' THEN ? ELSE time_zone END, updated_at = ? WHERE id = ?",
            (
                details.name.strip(),
                details.phone,
                details.phone,
                details.time_zone,
                details.time_zone,
                stamp,
                row["id"],
            ),
        )
        return str(row["id"])
    customer_id = new_id("customer")
    conn.execute(
        "INSERT INTO customers (id, email, name, phone, time_zone, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (customer_id, email, details.name.strip(), details.phone, details.time_zone, stamp, stamp),
    )
    return customer_id


def check_answers(kind: sqlite3.Row, answers: dict[str, Any], *, strict: bool = True) -> list[dict[str, Any]]:
    """The type's questions with the customer's answers, checked; in the type's order. Staff
    booking for someone (`strict=False`) may leave required questions blank."""
    checked = []
    for question in json.loads(kind["questions"]):
        raw = answers.get(question["id"])
        value: Any
        if question["kind"] == "checkbox":
            value = bool(raw)
            if strict and question["required"] and not value:
                raise ProblemError(422, "answer-needed", f"Please tick “{question['label']}”", None)
        else:
            value = str(raw if raw is not None else "").strip()[:2000]
            if strict and question["required"] and not value:
                raise ProblemError(422, "answer-needed", f"Please answer “{question['label']}”", None)
            if question["kind"] == "choice" and value and value not in question["options"]:
                raise ProblemError(422, "bad-answer", f"Choose one of the options for “{question['label']}”", None)
        checked.append({"id": question["id"], "label": question["label"], "answer": value})
    return checked


def location_for(conn: sqlite3.Connection, kind: sqlite3.Row, given: str | None) -> str:
    if kind["location_kind"] == "jitsi":
        base = (store.get(conn, "jitsi", {}) or {}).get("base_url") or JITSI_DEFAULT
        room = "".join(ch for ch in kind["name"].title() if ch.isalnum())[:30] or "Meeting"
        return f"{base.rstrip('/')}/{room}-{secrets.token_urlsafe(9).replace('-', 'x').replace('_', 'y')}"
    if kind["location_kind"] == "ask":
        return (given or "").strip()[:500]
    return str(kind["location_value"])


def _duration(kind: sqlite3.Row, wanted: int | None) -> int:
    if wanted is None or wanted == kind["duration"]:
        return int(kind["duration"])
    if wanted in json.loads(kind["durations"]):
        return wanted
    raise ProblemError(422, "bad-duration", "That length isn't offered for this booking type", None)


Also = Callable[[sqlite3.Connection, str], None]
"""Something to do inside a booking change's own transaction, with the booking's id: StudioHub's
automations keep their idempotency key with the booking it made (hubactions.py)."""


def create(
    conn: sqlite3.Connection, request: NewBooking, moment: datetime | None = None, *, also: Also | None = None
) -> str:
    """Book it, or raise ProblemError (409 slot-taken when the time is no longer free)."""
    moment = moment or datetime.now(UTC)
    start = request.start.astimezone(UTC).replace(microsecond=0)
    try:
        with transaction(conn):
            kind = conn.execute("SELECT * FROM booking_types WHERE id = ?", (request.type_id,)).fetchone()
            if kind is None:
                raise not_found("Booking type", request.type_id)
            if kind["kind"] == "group":
                raise ProblemError(
                    422, "is-a-group", "That's a group", "Give someone a place in one of its sessions instead."
                )
            user = conn.execute("SELECT * FROM users WHERE id = ?", (kind["user_id"],)).fetchone()
            if request.actor == "customer" and (not kind["active"] or not user["active"]):
                raise ProblemError(410, "not-bookable", "This can't be booked at the moment", None)
            length = _duration(kind, request.duration)
            if request.check_free and not availability.is_free(conn, kind, user, start, moment, duration=length):
                raise slot_taken()
            if kind["location_kind"] == "ask" and not (request.location_value or "").strip():
                raise ProblemError(422, "location-needed", "Say where or how you'd like to meet", None)
            answers = check_answers(kind, request.answers, strict=request.actor == "customer")
            customer_id = upsert_customer(conn, request.customer)
            booking_id = new_id("booking")
            pending = bool(kind["requires_approval"]) and request.actor == "customer"
            stamp = now()
            conn.execute(
                "INSERT INTO bookings (id, type_id, user_id, customer_id, title, start_utc, end_utc, buffer_before,"
                " buffer_after, status, location_kind, location_value, customer_tz, answers, staff_notes,"
                " manage_token, created_by, newsletter, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    booking_id,
                    kind["id"],
                    user["id"],
                    customer_id,
                    kind["name"],
                    utc_text(start),
                    utc_text(start + timedelta(minutes=length)),
                    kind["buffer_before"],
                    kind["buffer_after"],
                    "pending" if pending else "confirmed",
                    kind["location_kind"],
                    location_for(conn, kind, request.location_value),
                    request.customer_tz,
                    json.dumps(answers),
                    request.staff_notes,
                    manage_token(),
                    request.actor,
                    int(request.newsletter and bool(kind["newsletter"])),
                    stamp,
                    stamp,
                ),
            )
            audit.record(
                conn, request.actor, "booking.requested" if pending else "booking.created", booking_id,
                start=utc_text(start), user=user["id"], customer=customer_id,
            )  # fmt: skip
            events.booking_changed(
                conn, booking_id, "requested" if pending else "created", by=request.actor,
                notify_customer=request.notify_customer,
            )  # fmt: skip
            if also is not None:
                also(conn, booking_id)
    except sqlite3.IntegrityError as error:
        if "overlaps" in str(error):
            raise slot_taken() from None
        raise
    return booking_id


def get(conn: sqlite3.Connection, booking_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    if row is None:
        raise not_found("Booking", booking_id)
    found: sqlite3.Row = row
    return found


def by_token(conn: sqlite3.Connection, token: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM bookings WHERE manage_token = ?", (token,)).fetchone()
    if row is None:
        raise ProblemError(404, "not-found", "We couldn't find that booking", "Check the link in your email.")
    found: sqlite3.Row = row
    return found


ACTIVE = ("pending", "confirmed")


def customer_may_change(conn: sqlite3.Connection, booking: sqlite3.Row, what: str, moment: datetime) -> str | None:
    """Why the customer can't cancel or reschedule this booking themselves, or None if they can."""
    if booking["status"] not in ACTIVE:
        return (
            "This booking has already been cancelled."
            if booking["status"] == "cancelled"
            else "This booking can't be changed."
        )
    if parse_utc(booking["start_utc"]) <= moment:
        return "This appointment has already started."
    kind = conn.execute("SELECT * FROM booking_types WHERE id = ?", (booking["type_id"],)).fetchone()
    if kind is None:
        return "Please contact us to change this booking."
    if booking["session_id"] and what == "reschedule":
        return "A place in a group can't be moved; cancel it and book another session."
    if what == "cancel" and booking["credit"] == "held":
        return None  # up to the start: early gives the class back, late uses it (credits.py)
    if not kind[f"allow_{what}"]:
        action = "cancellation" if what == "cancel" else "rescheduling"
        return f"Online {action} isn't available for this booking; please contact us."
    if parse_utc(booking["start_utc"]) - moment < timedelta(minutes=kind["change_notice"]):
        hours = kind["change_notice"] / 60
        notice = "an hour's" if hours == 1 else f"{hours:g} hours'"
        return f"Changes need at least {notice} notice; please contact us."
    return None


def reschedule(
    conn: sqlite3.Connection,
    booking_id: str,
    start: datetime,
    *,
    actor: str,
    check_free: bool = True,
    user_id: str | None = None,
    moment: datetime | None = None,
    notify_customer: bool = True,
) -> None:
    """Move a booking (and, for staff, optionally to someone else). Same rules as booking."""
    moment = moment or datetime.now(UTC)
    start = start.astimezone(UTC).replace(microsecond=0)
    try:
        with transaction(conn):
            booking = get(conn, booking_id)
            if booking["status"] not in ACTIVE:
                raise ProblemError(409, "not-active", "Only upcoming bookings can be moved", None)
            if booking["session_id"]:
                raise ProblemError(
                    409, "in-a-session", "A place moves with its session", "Move the session, or cancel this place."
                )
            if actor == "customer":
                why = customer_may_change(conn, booking, "reschedule", moment)
                if why:
                    raise ProblemError(409, "cant-change", "This booking can't be moved online", why)
            target_user = user_id or booking["user_id"]
            user = conn.execute("SELECT * FROM users WHERE id = ?", (target_user,)).fetchone()
            if user is None or not user["active"]:
                raise ProblemError(422, "unknown-user", "Choose someone on the team who's switched on", None)
            kind = conn.execute("SELECT * FROM booking_types WHERE id = ?", (booking["type_id"],)).fetchone()
            length = int((parse_utc(booking["end_utc"]) - parse_utc(booking["start_utc"])).total_seconds() // 60)
            if check_free:
                if kind is None:
                    raise ProblemError(409, "no-type", "Its booking type was removed", "Staff can still move it.")
                if not availability.is_free(conn, kind, user, start, moment, duration=length, exclude=booking_id):
                    raise slot_taken()
            conn.execute(
                "UPDATE bookings SET start_utc = ?, end_utc = ?, user_id = ?, sequence = sequence + 1, updated_at = ?"
                " WHERE id = ?",
                (utc_text(start), utc_text(start + timedelta(minutes=length)), target_user, now(), booking_id),
            )
            audit.record(
                conn, actor, "booking.rescheduled", booking_id,
                was=booking["start_utc"], now=utc_text(start), user=target_user,
            )  # fmt: skip
            events.booking_changed(conn, booking_id, "rescheduled", by=actor, notify_customer=notify_customer)
    except sqlite3.IntegrityError as error:
        if "overlaps" in str(error):
            raise slot_taken() from None
        raise


def cancel(
    conn: sqlite3.Connection,
    booking_id: str,
    *,
    actor: str,
    reason: str = "",
    moment: datetime | None = None,
    notify_customer: bool = True,
    also: Also | None = None,
    give_back: bool | None = None,
) -> None:
    """`give_back`: staff choosing whether a place's classes come back (default yes). A customer
    or member gets them back when cancelling before the organisation's cut-off."""
    moment = moment or datetime.now(UTC)
    with transaction(conn):
        booking = get(conn, booking_id)
        if actor in ("customer", "member"):
            why = customer_may_change(conn, booking, "cancel", moment)
            if why:
                raise ProblemError(409, "cant-change", "This booking can't be cancelled online", why)
        elif booking["status"] not in ACTIVE:
            raise ProblemError(409, "not-active", "It's already cancelled or finished", None)
        conn.execute(
            "UPDATE bookings SET status = 'cancelled', cancel_reason = ?, cancelled_by = ?, sequence = sequence + 1,"
            " updated_at = ? WHERE id = ?",
            (reason.strip()[:500], actor, now(), booking_id),
        )
        credits.on_cancel(conn, booking, actor, moment, give_back)
        if booking["session_id"]:
            from . import waitlist

            waitlist.offer_next(conn, booking["session_id"], moment)
        audit.record(conn, actor, "booking.cancelled", booking_id, reason=reason)
        events.booking_changed(conn, booking_id, "cancelled", by=actor, notify_customer=notify_customer)
        if also is not None:
            also(conn, booking_id)


def decide(conn: sqlite3.Connection, booking_id: str, approve: bool, *, actor: str, reason: str = "") -> None:
    """Approve or decline a booking that needed approval."""
    with transaction(conn):
        booking = get(conn, booking_id)
        if booking["status"] != "pending":
            raise ProblemError(409, "not-pending", "This booking isn't waiting for approval", None)
        status = "confirmed" if approve else "declined"
        conn.execute(
            "UPDATE bookings SET status = ?, cancel_reason = ?, sequence = sequence + 1, updated_at = ? WHERE id = ?",
            (status, "" if approve else reason.strip()[:500], now(), booking_id),
        )
        audit.record(conn, actor, f"booking.{'approved' if approve else 'declined'}", booking_id, reason=reason)
        events.booking_changed(conn, booking_id, "approved" if approve else "declined", by=actor)


def mark_no_show(conn: sqlite3.Connection, booking_id: str, *, actor: str, no_show: bool = True) -> None:
    with transaction(conn):
        booking = get(conn, booking_id)
        wanted = "no_show" if no_show else "confirmed"
        if booking["status"] not in ("confirmed", "no_show"):
            raise ProblemError(409, "not-confirmed", "Only confirmed bookings can be marked", None)
        if parse_utc(booking["start_utc"]) > datetime.now(UTC):
            raise ProblemError(409, "not-yet", "It hasn't happened yet", None)
        conn.execute("UPDATE bookings SET status = ?, updated_at = ? WHERE id = ?", (wanted, now(), booking_id))
        if no_show:
            credits.decide(conn, booking_id, "use")
        audit.record(conn, actor, "booking.no_show" if no_show else "booking.showed", booking_id)
        if no_show:
            events.booking_changed(conn, booking_id, "no_show", by=actor, notify_customer=False)


def detail(conn: sqlite3.Connection, booking_id: str) -> dict[str, Any]:
    """Everything about a booking, for the team."""
    row = conn.execute(
        "SELECT b.*, u.name AS user_name, u.time_zone AS user_tz, c.name AS customer_name, c.email AS customer_email,"
        " c.phone AS customer_phone, t.colour AS colour, t.slug AS type_slug"
        " FROM bookings b JOIN users u ON u.id = b.user_id JOIN customers c ON c.id = b.customer_id"
        " LEFT JOIN booking_types t ON t.id = b.type_id WHERE b.id = ?",
        (booking_id,),
    ).fetchone()
    if row is None:
        raise not_found("Booking", booking_id)
    return serialise(row)


def serialise(row: sqlite3.Row) -> dict[str, Any]:
    keys = row.keys()
    out = {
        k: row[k]
        for k in (
            "id", "type_id", "user_id", "customer_id", "title", "start_utc", "end_utc", "status", "location_kind",
            "location_value", "customer_tz", "staff_notes", "created_by", "cancel_reason", "created_at", "updated_at",
        )
    }  # fmt: skip
    out["answers"] = json.loads(row["answers"])
    out["newsletter"] = bool(row["newsletter"])
    out["session_id"] = row["session_id"]
    out["over"] = bool(row["over"])
    if "credit" in keys:
        out["credit"] = row["credit"]
        out["credit_count"] = row["credit_count"]
    for extra in ("user_name", "user_tz", "customer_name", "customer_email", "customer_phone", "colour", "type_slug"):
        if extra in keys:
            out[extra] = row[extra]
    return out


LIST_SQL = (
    "SELECT b.*, u.name AS user_name, u.time_zone AS user_tz, c.name AS customer_name, c.email AS customer_email,"
    " c.phone AS customer_phone, t.colour AS colour, t.slug AS type_slug"
    " FROM bookings b JOIN users u ON u.id = b.user_id JOIN customers c ON c.id = b.customer_id"
    " LEFT JOIN booking_types t ON t.id = b.type_id"
)
