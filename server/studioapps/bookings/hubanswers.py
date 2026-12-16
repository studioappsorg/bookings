"""
Bookings ·
server/studioapps/bookings/hubanswers.py

Questions Members asks Bookings straight away, through StudioHub (Bookings' `answers`), so a
member can book classes in the member area, signed in there:

- `classes.upcoming`: the timetable from a day, for some days, in the member's time zone, with
  places left and what each class costs from a pack. With `email`, which ones they've booked.
- `classes.book`: give the member a place. For a class that needs a pack Members has already
  held the classes, and passes `credit_ref`; Bookings remembers it to use or return later.
- `classes.cancel`: the member cancels their place. Before the cut-off the classes come back;
  later they're used. `late` in `classes.mine` says which it would be.
- `classes.mine`: the member's upcoming places.

Groups may ask two of these, to show a group's classes in its Events tab: `classes.types` (the
class types, to choose from in a group's settings) and `classes.upcoming` (each class carries its
`type_id`). Groups never books: that stays with Members.

The member is named by email: Members has signed them in. Each call is one transaction, so a
retry finds the same place (booking twice is refused as already booked; cancelling twice is
refused as already cancelled).

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from pydantic import EmailStr, Field, ValidationError

from . import bookings, credits, sessions, store, waitlist
from .db import parse_utc, utc_text
from .errors import ProblemError
from .schemas import Strict

CALLERS = ["members"]
TIMETABLE = ["members", "groups"]
"""Who may read the timetable: Members, and Groups for a group's Events."""

ANSWERS: list[dict[str, Any]] = [
    {"name": "classes.upcoming", "callers": TIMETABLE, "summary": "The timetable, with places left"},
    {"name": "classes.types", "callers": TIMETABLE, "summary": "The kinds of class, for a group's Events"},
    {"name": "classes.book", "callers": CALLERS, "summary": "Give a member a place in a class"},
    {"name": "classes.cancel", "callers": CALLERS, "summary": "A member cancels their place"},
    {"name": "classes.mine", "callers": CALLERS, "summary": "A member's upcoming places"},
    {"name": "classes.session", "callers": CALLERS, "summary": "One class, to book it"},
    {"name": "classes.wait", "callers": CALLERS, "summary": "A member joins a full class's waiting list"},
    {"name": "classes.leave", "callers": CALLERS, "summary": "A member leaves a waiting list"},
    {"name": "classes.accept", "callers": CALLERS, "summary": "A member takes a place offered from the waiting list"},
    {"name": "classes.decline", "callers": CALLERS, "summary": "A member lets an offered place go"},
]


class Upcoming(Strict):
    start: date
    days: Annotated[int, Field(ge=1, le=42)] = 7
    tz: Annotated[str, Field(max_length=64)] = "UTC"
    email: EmailStr | None = None


class Book(Strict):
    session_id: Annotated[str, Field(min_length=1, max_length=60)]
    email: EmailStr
    name: Annotated[str, Field(min_length=1, max_length=200)]
    tz: Annotated[str, Field(max_length=64)] = "UTC"
    credit_ref: Annotated[str, Field(max_length=200)] = ""
    """The hold Members made for this place (a class that needs a pack)."""


class Cancel(Strict):
    booking_id: Annotated[str, Field(min_length=1, max_length=60)]
    email: EmailStr
    reason: Annotated[str, Field(max_length=500)] = ""


class Mine(Strict):
    email: EmailStr


class Wait(Strict):
    session_id: Annotated[str, Field(min_length=1, max_length=60)]
    email: EmailStr
    name: Annotated[str, Field(min_length=1, max_length=200)]
    tz: Annotated[str, Field(max_length=64)] = "UTC"


class Entry(Strict):
    entry_id: Annotated[str, Field(min_length=1, max_length=60)]
    email: EmailStr
    credit_ref: Annotated[str, Field(max_length=200)] = ""
    """Accepting a class that needs a pack: the hold Members made."""


class One(Strict):
    session_id: Annotated[str, Field(min_length=1, max_length=60)]
    email: EmailStr | None = None


def _parse(model: type[Strict], body: dict[str, Any]) -> Any:
    try:
        return model.model_validate(body)
    except ValidationError as exc:
        raise ProblemError(422, "bad-question", "The question isn't valid", str(exc)[:300]) from None


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except Exception:  # an unknown zone
        return ZoneInfo("UTC")


SESSIONS = (
    "SELECT s.*, t.colour, t.min_notice, t.max_days_ahead, t.needs_credit, t.waitlist, t.credit_kind, t.credit_cost,"
    " t.description, u.name AS user_name, r.name AS room_name,"
    f" (SELECT COUNT(*) FROM bookings b WHERE b.session_id = s.id AND b.{sessions.HOLDS_PLACE})"
    " + (SELECT COUNT(*) FROM waitlist w WHERE w.session_id = s.id AND w.status = 'offered') AS booked"
    " FROM group_sessions s JOIN booking_types t ON t.id = s.type_id JOIN users u ON u.id = s.user_id"
    " LEFT JOIN rooms r ON r.id = s.room_id"
    " WHERE s.status = 'scheduled' AND t.kind = 'group' AND t.active = 1"
)


def _session_view(
    row: sqlite3.Row, moment: datetime, mine: dict[str, str], waiting: dict[str, dict[str, Any]] | None = None
) -> dict[str, Any]:
    start = parse_utc(row["start_utc"])
    left = max(0, row["capacity"] - row["booked"])
    opens = moment + timedelta(minutes=row["min_notice"]) <= start <= moment + timedelta(days=row["max_days_ahead"])
    return {
        "id": row["id"], "type_id": row["type_id"], "title": row["title"], "colour": row["colour"],
        "description": row["description"],
        "start_utc": row["start_utc"], "end_utc": row["end_utc"], "with": row["user_name"], "room": row["room_name"],
        "places_left": left, "full": left == 0,
        "open": opens,
        "needs_credit": bool(row["needs_credit"]), "credit_kind": row["credit_kind"], "credit_cost": row["credit_cost"],
        "booking_id": mine.get(row["id"]), "waitlist": bool(row["waitlist"]),
        "waiting": (waiting or {}).get(row["id"]),
    }  # fmt: skip


def _waiting(conn: sqlite3.Connection, email: str | None) -> dict[str, dict[str, Any]]:
    """The member's open waiting-list places, by session."""
    customer = _customer(conn, email) if email else None
    if customer is None:
        return {}
    rows = conn.execute(
        "SELECT * FROM waitlist WHERE customer_id = ? AND status IN ('waiting', 'offered')", (customer["id"],)
    ).fetchall()
    return {r["session_id"]: waitlist.view(conn, r) for r in rows}


def _customer(conn: sqlite3.Connection, email: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM customers WHERE email = ?", (email.lower(),)).fetchone()
    return row


def _mine(conn: sqlite3.Connection, email: str) -> list[sqlite3.Row]:
    customer = _customer(conn, email)
    if customer is None:
        return []
    return conn.execute(
        "SELECT b.*, s.capacity, u.name AS user_name, r.name AS room_name FROM bookings b"
        " JOIN group_sessions s ON s.id = b.session_id JOIN users u ON u.id = b.user_id"
        " LEFT JOIN rooms r ON r.id = s.room_id"
        " WHERE b.customer_id = ? AND b.status IN ('pending', 'confirmed') AND b.end_utc > ? ORDER BY b.start_utc",
        (customer["id"], utc_text(datetime.now(UTC))),
    ).fetchall()


def answer(conn: sqlite3.Connection, name: str, body: dict[str, Any], caller: str) -> dict[str, Any]:
    declared = next((a for a in ANSWERS if a["name"] == name), None)
    if declared is None:
        raise ProblemError(404, "not-found", f"Bookings doesn't answer {name}", None)
    if caller not in declared["callers"]:
        raise ProblemError(403, "not-allowed", f"Bookings doesn't answer {name} for {caller or 'that app'}", None)
    moment = datetime.now(UTC)
    org = store.organisation(conn)
    if name == "classes.upcoming":
        ask = _parse(Upcoming, body)
        zone = _zone(ask.tz)
        lo = max(datetime.combine(ask.start, datetime.min.time(), zone).astimezone(UTC), moment)
        hi = datetime.combine(ask.start + timedelta(days=ask.days), datetime.min.time(), zone).astimezone(UTC)
        rows = conn.execute(
            SESSIONS + " AND t.hidden = 0 AND s.start_utc >= ? AND s.start_utc < ? ORDER BY s.start_utc",
            (utc_text(lo), utc_text(hi)),
        ).fetchall()
        mine = {b["session_id"]: b["id"] for b in _mine(conn, str(ask.email))} if ask.email else {}
        waiting = _waiting(conn, str(ask.email) if ask.email else None)
        days: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            if parse_utc(row["start_utc"]) > moment + timedelta(days=row["max_days_ahead"]):
                continue
            day = parse_utc(row["start_utc"]).astimezone(zone).date().isoformat()
            days.setdefault(day, []).append(_session_view(row, moment, mine, waiting))
        return {"time_zone": str(zone), "days": days, "cutoff_minutes": int(org.get("credit_cutoff", 120)),
                "organisation": org.get("name", "")}  # fmt: skip
    if name == "classes.types":
        rows = conn.execute(
            "SELECT id, name FROM booking_types WHERE kind = 'group' AND active = 1 AND hidden = 0 ORDER BY name"
        ).fetchall()
        return {"types": [{"id": r["id"], "title": r["name"]} for r in rows]}
    if name == "classes.session":
        ask = _parse(One, body)
        row = conn.execute(SESSIONS + " AND s.id = ?", (ask.session_id,)).fetchone()
        if row is None or parse_utc(row["start_utc"]) <= moment:
            raise ProblemError(404, "not-found", "We couldn't find that class", "It may have been cancelled.")
        mine = {b["session_id"]: b["id"] for b in _mine(conn, str(ask.email))} if ask.email else {}
        waiting = _waiting(conn, str(ask.email) if ask.email else None)
        return {**_session_view(row, moment, mine, waiting), "detail": credits.session_detail(conn, row),
                "cutoff_minutes": int(org.get("credit_cutoff", 120))}  # fmt: skip
    if name == "classes.mine":
        ask = _parse(Mine, body)
        queued: list[dict[str, Any]] = []
        for session_id, w in _waiting(conn, str(ask.email)).items():
            row = conn.execute(SESSIONS + " AND s.id = ?", (session_id,)).fetchone()
            if row is not None:
                queued.append({
                    **w, "title": row["title"], "start_utc": row["start_utc"],
                    "needs_credit": bool(row["needs_credit"]),
                    "credit_kind": row["credit_kind"], "credit_cost": row["credit_cost"],
                    "detail": credits.session_detail(conn, row),
                })  # fmt: skip
        return {"places": [{
            "booking_id": b["id"], "session_id": b["session_id"], "title": b["title"], "start_utc": b["start_utc"],
            "end_utc": b["end_utc"], "with": b["user_name"], "room": b["room_name"], "credit": b["credit"],
            "credit_count": b["credit_count"], "late": b["credit"] == "held" and credits.late(conn, b, moment),
        } for b in _mine(conn, str(ask.email))], "cutoff_minutes": int(org.get("credit_cutoff", 120)),
            "waiting": queued}  # fmt: skip
    if name == "classes.book":
        ask = _parse(Book, body)
        row = conn.execute(SESSIONS + " AND s.id = ?", (ask.session_id,)).fetchone()
        if row is None:
            raise ProblemError(404, "not-found", "We couldn't find that class", "It may have been cancelled.")
        if row["needs_credit"] and not ask.credit_ref:
            raise ProblemError(409, "no-credit", "This class needs a pack or membership", None)
        booking_id = sessions.add_place(
            conn,
            sessions.NewPlace(
                session_id=ask.session_id,
                customer=bookings.CustomerIn(ask.name, str(ask.email), "", ask.tz),
                customer_tz=ask.tz,
                actor="member",
                credit="held" if row["needs_credit"] else "",
                credit_ref=ask.credit_ref if row["needs_credit"] else "",
                credit_count=int(row["credit_cost"]) if row["needs_credit"] else 0,
            ),
        )
        return {"booking_id": booking_id, "session": _session_view(
            conn.execute(SESSIONS + " AND s.id = ?", (ask.session_id,)).fetchone(), moment, {ask.session_id: booking_id}
        )}  # fmt: skip
    if name == "classes.wait":
        ask = _parse(Wait, body)
        entry = waitlist.join(conn, ask.session_id, bookings.CustomerIn(ask.name, str(ask.email), "", ask.tz),
                              via="member", tz=ask.tz)  # fmt: skip
        return waitlist.view(conn, entry)
    if name in ("classes.leave", "classes.accept", "classes.decline"):
        ask = _parse(Entry, body)
        entry = conn.execute(
            "SELECT w.* FROM waitlist w JOIN customers c ON c.id = w.customer_id WHERE w.id = ? AND c.email = ?",
            (ask.entry_id, str(ask.email).lower()),
        ).fetchone()
        if entry is None:
            raise ProblemError(404, "not-found", "We couldn't find that place on the waiting list", None)
        if name == "classes.leave":
            waitlist.leave(conn, entry["id"], "member")
            return {"status": "left"}
        if name == "classes.decline":
            waitlist.decline(conn, entry["id"], "member")
            return {"status": "declined"}
        row = conn.execute(SESSIONS + " AND s.id = ?", (entry["session_id"],)).fetchone()
        if row is None:
            raise ProblemError(404, "not-found", "We couldn't find that class", "It may have been cancelled.")
        waitlist.check_offer(entry, moment)
        if row["needs_credit"] and not ask.credit_ref:
            raise ProblemError(409, "no-credit", "This class needs a pack or membership", None)
        customer = conn.execute("SELECT * FROM customers WHERE id = ?", (entry["customer_id"],)).fetchone()
        booking_id = sessions.add_place(
            conn,
            sessions.NewPlace(
                session_id=entry["session_id"],
                customer=bookings.CustomerIn(customer["name"], customer["email"], "", entry["customer_tz"]),
                customer_tz=entry["customer_tz"], actor="member", offer_id=entry["id"],
                credit="held" if row["needs_credit"] else "", credit_ref=ask.credit_ref if row["needs_credit"] else "",
                credit_count=int(row["credit_cost"]) if row["needs_credit"] else 0,
            ),
        )  # fmt: skip
        return {"booking_id": booking_id}
    ask = _parse(Cancel, body)
    booking = conn.execute(
        "SELECT b.* FROM bookings b JOIN customers c ON c.id = b.customer_id WHERE b.id = ? AND c.email = ?",
        (ask.booking_id, str(ask.email).lower()),
    ).fetchone()
    if booking is None:
        raise ProblemError(404, "not-found", "We couldn't find that booking", None)
    late = booking["credit"] == "held" and credits.late(conn, booking, moment)

    def settled_by_members(c: sqlite3.Connection, booking_id: str) -> None:
        # Members asked, so Members uses or returns the classes itself with this answer.
        c.execute(
            "UPDATE bookings SET credit = CASE credit WHEN 'use' THEN 'used' ELSE 'returned' END"
            " WHERE id = ? AND credit IN ('use', 'return')",
            (booking_id,),
        )

    bookings.cancel(conn, booking["id"], actor="member", reason=ask.reason or "Cancelled in the member area",
                    moment=moment, also=settled_by_members)  # fmt: skip
    held = booking["credit"] == "held"
    return {"booking_id": booking["id"], "late": late, "credit": ("use" if late else "return") if held else "",
            "credit_ref": booking["credit_ref"] if held else ""}  # fmt: skip
