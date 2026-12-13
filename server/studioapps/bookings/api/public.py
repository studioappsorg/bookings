"""
Bookings ·
server/studioapps/bookings/api/public.py

/api/v1/public: what the booking pages use. No login.

Public pages show only what's needed to book: names, booking types and free times. Never other
bookings, private calendar events, customers or anyone's email address. A customer changes or
cancels through the private link in their confirmation email (`/manage/<token>`).

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any
from zoneinfo import ZoneInfo, available_timezones

from fastapi import APIRouter, Query, Request, Response
from pydantic import EmailStr, Field

from .. import availability, bookings, credits, engine, sessions, store, waitlist
from ..db import parse_utc, utc_text
from ..deps import Db
from ..errors import ProblemError
from ..people import LoginThrottle
from ..schemas import Strict

router = APIRouter(prefix="/public", tags=["Booking pages"])

MAX_RANGE_DAYS = 42


MEMBERS_BOOK = "/members/my/book/{session_id}"
"""Where a class that needs a pack is booked: Members' member area, beside Bookings behind the hub."""


def booking_throttle() -> LoginThrottle:
    """At most 20 bookings an hour from one address: enough for a busy front desk, not for a flood."""
    return LoginThrottle(limit=20, window=timedelta(hours=1))


def _zone(name: str | None) -> str:
    return name if name and name in available_timezones() else "UTC"


def _org(conn: sqlite3.Connection) -> dict[str, Any]:
    org = store.organisation(conn)
    return {k: org[k] for k in ("name", "accent", "logo_url", "website", "time_format", "week_starts")}


def _public_type(row: sqlite3.Row) -> dict[str, Any]:
    location = row["location_kind"]
    return {
        "slug": row["slug"],
        "name": row["name"],
        "description": row["description"],
        "colour": row["colour"],
        "duration": row["duration"],
        "durations": sorted({row["duration"], *json.loads(row["durations"])}),
        "location_kind": location,
        # The place is shown before booking for in-person and call-us appointments; meeting links
        # are only sent once booked.
        "location": row["location_value"]
        if location == "in_person" or (location == "phone" and row["phone_direction"] == "they_call")
        else "",
        "phone_direction": row["phone_direction"],
        "questions": json.loads(row["questions"]),
        "requires_approval": bool(row["requires_approval"]),
        "newsletter": bool(row["newsletter"]),
        "max_days_ahead": row["max_days_ahead"],
    }


def _public_user(row: sqlite3.Row) -> dict[str, Any]:
    return {"name": row["name"], "slug": row["slug"], "time_zone": row["time_zone"]}


def _user(conn: sqlite3.Connection, slug: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM users WHERE slug = ? AND active = 1", (slug,)).fetchone()
    if row is None:
        raise ProblemError(404, "not-found", "We couldn't find that booking page", "Check the address.")
    found: sqlite3.Row = row
    return found


def _type(conn: sqlite3.Connection, user: sqlite3.Row, slug: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM booking_types WHERE user_id = ? AND slug = ? AND active = 1 AND kind = 'appointment'",
        (user["id"], slug),
    ).fetchone()
    if row is None:
        raise ProblemError(404, "not-found", "We couldn't find that booking type", "It may have been removed.")
    found: sqlite3.Row = row
    return found


def _listed(conn: sqlite3.Connection, user_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM booking_types WHERE user_id = ? AND active = 1 AND hidden = 0 AND kind = 'appointment'"
        " ORDER BY position, created_at",
        (user_id,),
    )
    return [_public_type(r) for r in rows]


@router.get("/page", summary="The organisation's booking page: who can be booked")
def org_page(conn: Db) -> dict[str, Any]:
    people = []
    for row in conn.execute("SELECT * FROM users WHERE active = 1 ORDER BY name COLLATE NOCASE"):
        types = _listed(conn, row["id"])
        if types:
            people.append({**_public_user(row), "types": types})
    return {"organisation": _org(conn), "people": people, "groups": _groups(conn)}


# --------------------------------------------------------------------------- groups (classes)


def _groups(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Groups customers can book: active and listed."""
    rows = conn.execute(
        "SELECT t.*, u.name AS user_name FROM booking_types t JOIN users u ON u.id = t.user_id"
        " WHERE t.kind = 'group' AND t.active = 1 AND t.hidden = 0 ORDER BY t.name COLLATE NOCASE"
    ).fetchall()
    return [{**_public_type(r), "capacity": r["capacity"]} for r in rows]


def _group(conn: sqlite3.Connection, slug: str) -> sqlite3.Row:
    """A group by its address. Groups belong to the business, so the first active one wins."""
    row = conn.execute(
        "SELECT * FROM booking_types WHERE kind = 'group' AND active = 1 AND slug = ? ORDER BY created_at LIMIT 1",
        (slug,),
    ).fetchone()
    if row is None:
        raise ProblemError(404, "not-found", "We couldn't find that class", "It may have been removed.")
    found: sqlite3.Row = row
    return found


def _public_session(row: sqlite3.Row, *, moment: datetime, members: bool = False) -> dict[str, Any]:
    """`members`: behind the hub, where a class that needs a pack is booked in the member area
    (`members_url`)."""
    start = parse_utc(row["start_utc"])
    left = max(0, row["capacity"] - row["booked"])
    return {
        "id": row["id"],
        "title": row["title"],
        "type_slug": row["type_slug"],
        "colour": row["colour"],
        "start_utc": row["start_utc"],
        "end_utc": row["end_utc"],
        "with": row["user_name"],
        "room": row["room_name"],
        "places_left": left,
        "full": left == 0,
        # Booking opens `max_days_ahead` before and closes `min_notice` before the start.
        "open": moment + timedelta(minutes=row["min_notice"])
        <= start
        <= moment + timedelta(days=row["max_days_ahead"]),
        "members_url": MEMBERS_BOOK.format(session_id=row["id"]) if members and row["needs_credit"] else None,
        "waitlist": bool(row["waitlist"]),
    }


@router.get("/classes", summary="Group sessions customers can book, by date in their zone")
def classes(
    conn: Db,
    request: Request,
    start: date,
    days: Annotated[int, Query(ge=1, le=MAX_RANGE_DAYS)] = 7,
    tz: Annotated[str, Query(max_length=64)] = "UTC",
    group: Annotated[str | None, Query(max_length=60)] = None,
) -> dict[str, Any]:
    """Sessions of listed groups, a week (or up to six) at a time from `start`, with places
    left. Sessions that have started, or that are further ahead than their group can be booked,
    aren't shown; ones that have closed for booking are, marked `open: false`."""
    zone = ZoneInfo(_zone(tz))
    lo = max(datetime.combine(start, datetime.min.time(), zone).astimezone(UTC), datetime.now(UTC))
    hi = datetime.combine(start + timedelta(days=days), datetime.min.time(), zone).astimezone(UTC)
    moment = datetime.now(UTC)
    rows = conn.execute(
        "SELECT s.*, t.slug AS type_slug, t.colour, t.min_notice, t.max_days_ahead, t.needs_credit, t.waitlist,"
        " u.name AS user_name,"
        " r.name AS room_name,"
        f" (SELECT COUNT(*) FROM bookings b WHERE b.session_id = s.id AND b.{sessions.HOLDS_PLACE})"
        " + (SELECT COUNT(*) FROM waitlist w WHERE w.session_id = s.id AND w.status = 'offered') AS booked"
        " FROM group_sessions s JOIN booking_types t ON t.id = s.type_id JOIN users u ON u.id = s.user_id"
        " LEFT JOIN rooms r ON r.id = s.room_id"
        " WHERE s.status = 'scheduled' AND t.kind = 'group' AND t.active = 1 AND t.hidden = 0"
        " AND s.start_utc >= ? AND s.start_utc < ? AND (? IS NULL OR t.slug = ?) ORDER BY s.start_utc",
        (utc_text(lo), utc_text(hi), group, group),
    ).fetchall()
    by_day: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if parse_utc(row["start_utc"]) > moment + timedelta(days=row["max_days_ahead"]):
            continue
        day = parse_utc(row["start_utc"]).astimezone(zone).date().isoformat()
        by_day.setdefault(day, []).append(
            _public_session(row, moment=moment, members=credits.active(request.app.state.settings))
        )
    return {
        "organisation": _org(conn),
        "time_zone": str(zone),
        "groups": _groups(conn),
        "group": _public_type(_group(conn, group)) if group else None,
        "days": by_day,
    }


def _bookable_session(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT s.*, t.slug AS type_slug, t.colour, t.min_notice, t.max_days_ahead, t.needs_credit, t.waitlist,"
        " u.name AS user_name,"
        " r.name AS room_name,"
        f" (SELECT COUNT(*) FROM bookings b WHERE b.session_id = s.id AND b.{sessions.HOLDS_PLACE})"
        " + (SELECT COUNT(*) FROM waitlist w WHERE w.session_id = s.id AND w.status = 'offered') AS booked"
        " FROM group_sessions s JOIN booking_types t ON t.id = s.type_id JOIN users u ON u.id = s.user_id"
        " LEFT JOIN rooms r ON r.id = s.room_id"
        " WHERE s.id = ? AND s.status = 'scheduled' AND t.kind = 'group' AND t.active = 1",
        (session_id,),
    ).fetchone()
    if row is None or parse_utc(row["start_utc"]) <= datetime.now(UTC):
        raise ProblemError(404, "not-found", "We couldn't find that session", "It may have been cancelled.")
    found: sqlite3.Row = row
    return found


@router.get("/sessions/{session_id}", summary="One group session, with its booking form")
def session_page(session_id: str, request: Request, conn: Db) -> dict[str, Any]:
    row = _bookable_session(conn, session_id)
    kind = conn.execute("SELECT * FROM booking_types WHERE id = ?", (row["type_id"],)).fetchone()
    return {
        **_public_session(row, moment=datetime.now(UTC), members=credits.active(request.app.state.settings)),
        "group": _public_type(kind),
        "organisation": _org(conn),
    }


class PlaceIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    email: EmailStr
    phone: Annotated[str, Field(max_length=40)] = ""
    time_zone: Annotated[str, Field(max_length=64)] = "UTC"
    answers: dict[str, Any] = {}
    newsletter: bool = False
    website: Annotated[str, Field(max_length=200)] = ""
    """Left empty by people; bots fill it in (it's hidden on the page)."""


@router.post("/sessions/{session_id}/book", status_code=201, summary="Book a place")
def book_place(session_id: str, body: PlaceIn, request: Request, conn: Db) -> dict[str, Any]:
    """Places are counted again before booking. 409 `session-full`: the last one just went."""
    key = f"book:{_client(request)}"
    throttle: LoginThrottle = request.app.state.booking_throttle
    if throttle.blocked(key):
        raise ProblemError(429, "too-many-bookings", "Too many bookings from here", "Please try again later.")
    if body.website:
        raise ProblemError(422, "rejected", "Your booking couldn't be made", None)
    session = _bookable_session(conn, session_id)
    kind = conn.execute("SELECT * FROM booking_types WHERE id = ?", (session["type_id"],)).fetchone()
    if credits.needs(request.app.state.settings, kind):
        raise ProblemError(
            409, "members-only", "Book this class in the member area",
            "It needs a class pack or membership. Sign in to the member area to book with yours.",
            members_url=MEMBERS_BOOK.format(session_id=session_id),
        )  # fmt: skip
    throttle.failed(key)
    zone = _zone(body.time_zone)
    booking_id = sessions.add_place(
        conn,
        sessions.NewPlace(
            session_id=session_id,
            customer=bookings.CustomerIn(body.name, str(body.email), body.phone.strip(), zone),
            answers=body.answers,
            customer_tz=zone,
            newsletter=body.newsletter,
        ),
    )
    return _manage_view(conn, bookings.get(conn, booking_id))


class WaitIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    email: EmailStr
    phone: Annotated[str, Field(max_length=40)] = ""
    time_zone: Annotated[str, Field(max_length=64)] = "UTC"
    website: Annotated[str, Field(max_length=200)] = ""


@router.post("/sessions/{session_id}/wait", status_code=201, summary="Join a full class's waiting list")
def join_waitlist(session_id: str, body: WaitIn, request: Request, conn: Db) -> dict[str, Any]:
    """When a place comes free, the first in line is emailed and has until a deadline to take it.
    409 `not-full`: there's a place, so book it."""
    key = f"book:{_client(request)}"
    throttle: LoginThrottle = request.app.state.booking_throttle
    if throttle.blocked(key):
        raise ProblemError(429, "too-many-bookings", "Too many bookings from here", "Please try again later.")
    if body.website:
        raise ProblemError(422, "rejected", "That couldn't be done", None)
    session = _bookable_session(conn, session_id)
    kind = conn.execute("SELECT * FROM booking_types WHERE id = ?", (session["type_id"],)).fetchone()
    if credits.needs(request.app.state.settings, kind):
        raise ProblemError(
            409, "members-only", "Join this class's waiting list in the member area", None,
            members_url=MEMBERS_BOOK.format(session_id=session_id),
        )  # fmt: skip
    throttle.failed(key)
    zone = _zone(body.time_zone)
    entry = waitlist.join(conn, session_id, bookings.CustomerIn(body.name, str(body.email), body.phone.strip(), zone),
                          via="public", tz=zone)  # fmt: skip
    return waitlist.view(conn, entry)


def _offer_view(conn: sqlite3.Connection, request: Request, entry: sqlite3.Row) -> dict[str, Any]:
    session = conn.execute(
        "SELECT s.*, t.slug AS type_slug, t.colour, t.min_notice, t.max_days_ahead, t.needs_credit, t.waitlist,"
        " u.name AS user_name, r.name AS room_name, s.capacity AS booked FROM group_sessions s"
        " JOIN booking_types t ON t.id = s.type_id JOIN users u ON u.id = s.user_id"
        " LEFT JOIN rooms r ON r.id = s.room_id WHERE s.id = ?",
        (entry["session_id"],),
    ).fetchone()
    return {
        **waitlist.view(conn, entry),
        "session": _public_session(
            session, moment=datetime.now(UTC), members=credits.active(request.app.state.settings)
        ),
        "organisation": _org(conn),
    }


@router.get("/offers/{token}", summary="A place offered from a waiting list")
def offer(token: str, request: Request, conn: Db) -> dict[str, Any]:
    entry = waitlist.by_token(conn, token)
    if entry["status"] == "offered" and entry["offer_until"] and parse_utc(entry["offer_until"]) <= datetime.now(UTC):
        waitlist.sweep(conn)
        entry = waitlist.get(conn, entry["id"])
    return _offer_view(conn, request, entry)


@router.post("/offers/{token}/accept", status_code=201, summary="Take a place offered from a waiting list")
def accept_offer(token: str, request: Request, conn: Db) -> dict[str, Any]:
    """410 `offer-gone` once the deadline has passed. For a class that needs a pack, 409
    `members-only`: take it in the member area."""
    entry = waitlist.by_token(conn, token)
    session = conn.execute("SELECT * FROM group_sessions WHERE id = ?", (entry["session_id"],)).fetchone()
    kind = conn.execute("SELECT * FROM booking_types WHERE id = ?", (session["type_id"],)).fetchone()
    if credits.needs(request.app.state.settings, kind):
        raise ProblemError(
            409, "members-only", "Take this place in the member area", None,
            members_url=MEMBERS_BOOK.format(session_id=entry["session_id"]),
        )  # fmt: skip
    waitlist.check_offer(entry)
    customer = conn.execute("SELECT * FROM customers WHERE id = ?", (entry["customer_id"],)).fetchone()
    booking_id = sessions.add_place(
        conn,
        sessions.NewPlace(
            session_id=entry["session_id"],
            customer=bookings.CustomerIn(customer["name"], customer["email"], customer["phone"], entry["customer_tz"]),
            customer_tz=entry["customer_tz"],
            offer_id=entry["id"],
        ),
    )
    return _manage_view(conn, bookings.get(conn, booking_id))


@router.post("/offers/{token}/decline", summary="Let a place offered from a waiting list go")
def decline_offer(token: str, conn: Db) -> dict[str, Any]:
    entry = waitlist.by_token(conn, token)
    waitlist.decline(conn, entry["id"], "customer")
    return {"status": "declined"}


@router.post("/offers/{token}/leave", summary="Leave a waiting list")
def leave_waitlist(token: str, conn: Db) -> dict[str, Any]:
    entry = waitlist.by_token(conn, token)
    waitlist.leave(conn, entry["id"], "customer")
    return {"status": "left"}


@router.get("/users/{slug}", summary="Someone's booking page")
def user_page(slug: str, conn: Db) -> dict[str, Any]:
    user = _user(conn, slug)
    return {"organisation": _org(conn), "user": _public_user(user), "types": _listed(conn, user["id"])}


@router.get("/users/{slug}/types/{type_slug}", summary="A booking type's page")
def type_page(slug: str, type_slug: str, conn: Db) -> dict[str, Any]:
    user = _user(conn, slug)
    return {"organisation": _org(conn), "user": _public_user(user), "type": _public_type(_type(conn, user, type_slug))}


def _days(
    conn: sqlite3.Connection,
    kind: sqlite3.Row,
    user: sqlite3.Row,
    start: date,
    end: date,
    tz: str,
    duration: int | None,
    exclude: str | None = None,
) -> dict[str, Any]:
    if end < start:
        raise ProblemError(422, "bad-range", "The end date is before the start", None)
    end = min(end, start + timedelta(days=MAX_RANGE_DAYS))
    zone = ZoneInfo(tz)
    lo = datetime.combine(start, datetime.min.time(), zone)
    hi = datetime.combine(end + timedelta(days=1), datetime.min.time(), zone)
    if duration is not None and duration != kind["duration"] and duration not in json.loads(kind["durations"]):
        raise ProblemError(422, "bad-duration", "That length isn't offered", None)
    starts = availability.free_times(
        conn, kind, user, lo.astimezone(UTC), hi.astimezone(UTC), datetime.now(UTC), duration=duration, exclude=exclude
    )
    grouped = engine.group_by_date(starts, tz)
    return {"time_zone": tz, "days": {day: [utc_text(s) for s in found] for day, found in grouped.items()}}


@router.get("/users/{slug}/types/{type_slug}/slots", summary="Free times, grouped by date in the customer's zone")
def slots(
    slug: str,
    type_slug: str,
    conn: Db,
    start: date,
    end: date,
    tz: Annotated[str, Query(max_length=64)] = "UTC",
    duration: int | None = None,
) -> dict[str, Any]:
    user = _user(conn, slug)
    return _days(conn, _type(conn, user, type_slug), user, start, end, _zone(tz), duration)


class BookIn(Strict):
    start: datetime
    duration: int | None = None
    name: Annotated[str, Field(min_length=1, max_length=200)]
    email: EmailStr
    phone: Annotated[str, Field(max_length=40)] = ""
    time_zone: Annotated[str, Field(max_length=64)] = "UTC"
    answers: dict[str, Any] = {}
    location: Annotated[str, Field(max_length=500)] = ""
    newsletter: bool = False
    website: Annotated[str, Field(max_length=200)] = ""
    """Left empty by people; bots fill it in (it's hidden on the page)."""


def _client(request: Request) -> str:
    return request.client.host if request.client else "-"


@router.post("/users/{slug}/types/{type_slug}/book", status_code=201, summary="Book")
def book(slug: str, type_slug: str, body: BookIn, request: Request, conn: Db) -> dict[str, Any]:
    """The time is checked again before booking. 409 `slot-taken`: someone else just took it."""
    key = f"book:{_client(request)}"
    throttle: LoginThrottle = request.app.state.booking_throttle
    if throttle.blocked(key):
        raise ProblemError(429, "too-many-bookings", "Too many bookings from here", "Please try again later.")
    if body.website:
        raise ProblemError(422, "rejected", "Your booking couldn't be made", None)
    if body.start.tzinfo is None:
        raise ProblemError(422, "bad-start", "The start time needs its time zone", None)
    user = _user(conn, slug)
    kind = _type(conn, user, type_slug)
    throttle.failed(key)  # counts every attempt
    booking_id = bookings.create(
        conn,
        bookings.NewBooking(
            type_id=kind["id"],
            start=body.start,
            duration=body.duration,
            customer=bookings.CustomerIn(body.name, str(body.email), body.phone.strip(), _zone(body.time_zone)),
            answers=body.answers,
            customer_tz=_zone(body.time_zone),
            newsletter=body.newsletter,
            location_value=body.location,
        ),
    )
    return _manage_view(conn, bookings.get(conn, booking_id))


def _manage_view(conn: sqlite3.Connection, booking: sqlite3.Row) -> dict[str, Any]:
    """What the customer sees of their booking."""
    kind = conn.execute("SELECT * FROM booking_types WHERE id = ?", (booking["type_id"],)).fetchone()
    user = conn.execute("SELECT * FROM users WHERE id = ?", (booking["user_id"],)).fetchone()
    customer = conn.execute("SELECT name, email FROM customers WHERE id = ?", (booking["customer_id"],)).fetchone()
    moment = datetime.now(UTC)
    show_place = booking["status"] in ("confirmed",)
    return {
        "token": booking["manage_token"],
        "status": booking["status"],
        "title": booking["title"],
        "start_utc": booking["start_utc"],
        "end_utc": booking["end_utc"],
        "time_zone": booking["customer_tz"],
        "with": _public_user(user),
        "customer": {"name": customer["name"], "email": customer["email"]},
        "location_kind": booking["location_kind"],
        "location": booking["location_value"] if show_place else "",
        "phone_direction": kind["phone_direction"] if kind else "we_call",
        "instructions": kind["instructions"] if kind else "",
        "form_link": kind["form_link"] if kind else "",
        "type_slug": kind["slug"] if kind else None,
        "organisation": _org(conn),
        "cant_cancel": bookings.customer_may_change(conn, booking, "cancel", moment),
        "cant_reschedule": bookings.customer_may_change(conn, booking, "reschedule", moment),
        "cancel_reason": booking["cancel_reason"],
        "group": bool(booking["session_id"]),
    }


@router.get("/manage/{token}", summary="A customer's booking, from their private link")
def manage(token: str, conn: Db) -> dict[str, Any]:
    return _manage_view(conn, bookings.by_token(conn, token))


@router.get("/manage/{token}/slots", summary="Free times to move a booking to")
def manage_slots(
    token: str, conn: Db, start: date, end: date, tz: Annotated[str, Query(max_length=64)] = "UTC"
) -> dict[str, Any]:
    booking = bookings.by_token(conn, token)
    kind = conn.execute("SELECT * FROM booking_types WHERE id = ?", (booking["type_id"],)).fetchone()
    user = conn.execute("SELECT * FROM users WHERE id = ?", (booking["user_id"],)).fetchone()
    if kind is None:
        raise ProblemError(409, "cant-change", "Please contact us to move this booking", None)
    length = int((parse_utc(booking["end_utc"]) - parse_utc(booking["start_utc"])).total_seconds() // 60)
    return _days(conn, kind, user, start, end, _zone(tz), length, exclude=booking["id"])


class MoveIn(Strict):
    start: datetime


class CancelIn(Strict):
    reason: Annotated[str, Field(max_length=500)] = ""


@router.post("/manage/{token}/reschedule", summary="Move your booking")
def manage_reschedule(token: str, body: MoveIn, conn: Db) -> dict[str, Any]:
    booking = bookings.by_token(conn, token)
    bookings.reschedule(conn, booking["id"], body.start, actor="customer")
    return _manage_view(conn, bookings.get(conn, booking["id"]))


@router.post("/manage/{token}/cancel", summary="Cancel your booking")
def manage_cancel(token: str, body: CancelIn, request: Request, conn: Db) -> dict[str, Any]:
    """For a class that needs a pack: cancelling before the cut-off gives the class back; later
    uses it (`late` in the booking says which it would be)."""
    booking = bookings.by_token(conn, token)
    bookings.cancel(conn, booking["id"], actor="customer", reason=body.reason)
    credits.settle_now(conn, request, booking["id"])
    return _manage_view(conn, bookings.get(conn, booking["id"]))


@router.get("/manage/{token}/calendar.ics", summary="The booking as a calendar file")
def manage_calendar(token: str, request: Request, conn: Db) -> Response:
    from .. import notify
    from ..deps import get_account

    booking = bookings.by_token(conn, token)
    ctx = notify.Context(request.app.state.settings, get_account(request))
    row = conn.execute(
        "SELECT b.*, u.name AS user_name, u.email AS user_email, u.time_zone AS user_tz, c.name AS customer_name,"
        " c.email AS customer_email, c.phone AS customer_phone, t.instructions, t.form_link, t.phone_direction"
        " FROM bookings b JOIN users u ON u.id = b.user_id JOIN customers c ON c.id = b.customer_id"
        " LEFT JOIN booking_types t ON t.id = b.type_id WHERE b.id = ?",
        (booking["id"],),
    ).fetchone()
    body = notify.calendar_file(conn, ctx, row, notify.CUSTOMER)
    return Response(
        body,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="booking.ics"'},
    )
