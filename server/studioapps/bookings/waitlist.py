"""
Bookings ·
server/studioapps/bookings/waitlist.py

Waiting lists for full classes (a group type with `waitlist` on).

People join a full session's list: from the public timetable, from the member area (Members asks,
for classes that need a pack), or staff add them. When a place comes free (a cancel, more places,
someone off the list declining), the first in line is **offered** it until a deadline, and the
place is kept for them meanwhile: nobody else can take it. They're emailed a link.

- **Accepting** books the place. For a class that needs a pack, Members holds the class first
  (the offer email sends them to the member area), so the class is only taken if they accept.
- **Declining**, or the deadline passing, offers it to the next.

The deadline is `waitlist_offer` minutes (organisation setting, 2 hours unless changed), but never
past half the time left before the class, so there's still time for the next person. Nothing is
offered in the last `LAST_CALL` before a class starts.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from . import audit, bookings, outbox, store
from .db import now, parse_utc, transaction, utc_text
from .errors import ProblemError
from .ids import new_id

LAST_CALL = timedelta(minutes=15)
"""No offers closer to the start than this."""

SHORTEST = timedelta(minutes=10)
"""The least time anyone gets to accept."""

OPEN = ("waiting", "offered")


def _session(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT s.*, t.waitlist, t.needs_credit, t.active FROM group_sessions s JOIN booking_types t"
        " ON t.id = s.type_id WHERE s.id = ?",
        (session_id,),
    ).fetchone()
    if row is None:
        raise ProblemError(404, "not-found", "We couldn't find that session", None)
    found: sqlite3.Row = row
    return found


def offers(conn: sqlite3.Connection, session_id: str, besides: str = "") -> int:
    """Places kept for people who've been offered them (other than `besides`)."""
    return int(conn.execute(
        "SELECT COUNT(*) FROM waitlist WHERE session_id = ? AND status = 'offered' AND id != ?", (session_id, besides)
    ).fetchone()[0])  # fmt: skip


def position(conn: sqlite3.Connection, entry: sqlite3.Row) -> int:
    """1 for the first in line."""
    return 1 + int(conn.execute(
        "SELECT COUNT(*) FROM waitlist WHERE session_id = ? AND status = 'waiting' AND created_at < ?",
        (entry["session_id"], entry["created_at"]),
    ).fetchone()[0])  # fmt: skip


def view(conn: sqlite3.Connection, entry: sqlite3.Row) -> dict[str, Any]:
    customer = conn.execute("SELECT name, email FROM customers WHERE id = ?", (entry["customer_id"],)).fetchone()
    return {
        "id": entry["id"], "session_id": entry["session_id"], "status": entry["status"], "via": entry["via"],
        "name": customer["name"] if customer else "", "email": customer["email"] if customer else "",
        "position": position(conn, entry) if entry["status"] == "waiting" else None,
        "offer_until": entry["offer_until"] if entry["status"] == "offered" else None,
        "booking_id": entry["booking_id"], "created_at": entry["created_at"],
    }  # fmt: skip


def of_session(conn: sqlite3.Connection, session_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM waitlist WHERE session_id = ? AND status IN ('waiting', 'offered') ORDER BY created_at",
        (session_id,),
    ).fetchall()
    return [view(conn, r) for r in rows]


def get(conn: sqlite3.Connection, entry_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM waitlist WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        raise ProblemError(404, "not-found", "We couldn't find that place on the waiting list", None)
    return row


def by_token(conn: sqlite3.Connection, token: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM waitlist WHERE token = ?", (token,)).fetchone()
    if row is None:
        raise ProblemError(404, "not-found", "We couldn't find that offer", "The link may be mistyped.")
    return row


def join(
    conn: sqlite3.Connection, session_id: str, customer: bookings.CustomerIn, *, via: str, tz: str = "UTC",
    moment: datetime | None = None,
) -> sqlite3.Row:  # fmt: skip
    """Put someone on a full session's waiting list (or return their place on it already)."""
    from .sessions import HOLDS_PLACE, taken

    moment = moment or datetime.now(UTC)
    with transaction(conn):
        session = _session(conn, session_id)
        if session["status"] != "scheduled" or parse_utc(session["start_utc"]) <= moment:
            raise ProblemError(409, "closed", "This class can't be waited for now", None)
        if not session["waitlist"] and via != "staff":
            raise ProblemError(409, "no-waitlist", "This class has no waiting list", None)
        if taken(conn, session_id) + offers(conn, session_id) < session["capacity"] and via != "staff":
            raise ProblemError(409, "not-full", "There's a place: book it", None)
        customer_id = bookings.upsert_customer(conn, customer)
        if conn.execute(
            f"SELECT 1 FROM bookings WHERE session_id = ? AND customer_id = ? AND {HOLDS_PLACE}",
            (session_id, customer_id),
        ).fetchone():
            raise ProblemError(409, "already-booked", "They already have a place in this class", None)
        there = conn.execute(
            "SELECT * FROM waitlist WHERE session_id = ? AND customer_id = ? AND status IN ('waiting', 'offered')",
            (session_id, customer_id),
        ).fetchone()
        if there is not None:
            found: sqlite3.Row = there
            return found
        entry_id, stamp = new_id("waitlist"), now()
        conn.execute(
            "INSERT INTO waitlist (id, session_id, customer_id, customer_tz, via, token, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (entry_id, session_id, customer_id, tz or "UTC", via, secrets.token_urlsafe(24), stamp, stamp),
        )
        audit.record(conn, via, "waitlist.joined", session_id, entry=entry_id)
        offer_next(conn, session_id, moment)  # staff adding to a session that has a place
        return get(conn, entry_id)


def leave(conn: sqlite3.Connection, entry_id: str, actor: str, moment: datetime | None = None) -> None:
    with transaction(conn):
        entry = get(conn, entry_id)
        if entry["status"] not in OPEN:
            return
        conn.execute("UPDATE waitlist SET status = 'left', updated_at = ? WHERE id = ?", (now(), entry_id))
        audit.record(conn, actor, "waitlist.left", entry["session_id"], entry=entry_id)
        if entry["status"] == "offered":
            offer_next(conn, entry["session_id"], moment)


def decline(conn: sqlite3.Connection, entry_id: str, actor: str, moment: datetime | None = None) -> None:
    with transaction(conn):
        entry = get(conn, entry_id)
        if entry["status"] != "offered":
            raise ProblemError(409, "not-offered", "There's no place offered to decline", None)
        conn.execute("UPDATE waitlist SET status = 'declined', updated_at = ? WHERE id = ?", (now(), entry_id))
        audit.record(conn, actor, "waitlist.declined", entry["session_id"], entry=entry_id)
        offer_next(conn, entry["session_id"], moment)


def check_offer(entry: sqlite3.Row, moment: datetime | None = None) -> None:
    """Raise unless this offer can still be accepted."""
    moment = moment or datetime.now(UTC)
    if entry["status"] == "booked":
        raise ProblemError(409, "accepted", "You've already taken this place", None)
    if entry["status"] != "offered" or (entry["offer_until"] and parse_utc(entry["offer_until"]) <= moment):
        raise ProblemError(410, "offer-gone", "This offer has ended", "The place has gone to the next person.")


def booked(conn: sqlite3.Connection, entry_id: str, booking_id: str) -> None:
    """The offer was accepted and its place booked (inside add_place's transaction)."""
    conn.execute(
        "UPDATE waitlist SET status = 'booked', booking_id = ?, updated_at = ? WHERE id = ?",
        (booking_id, now(), entry_id),
    )


def offer_next(conn: sqlite3.Connection, session_id: str, moment: datetime | None = None) -> int:
    """Offer free places to the next in line. Call inside a transaction. Returns how many."""
    from .sessions import taken

    moment = moment or datetime.now(UTC)
    session = _session(conn, session_id)
    start = parse_utc(session["start_utc"])
    if session["status"] != "scheduled" or start - moment < LAST_CALL:
        return 0
    free = session["capacity"] - taken(conn, session_id) - offers(conn, session_id)
    if free <= 0:
        return 0
    window = timedelta(minutes=int(store.organisation(conn).get("waitlist_offer", 120)))
    until = moment + max(SHORTEST, min(window, (start - moment) / 2))
    made = 0
    for entry in conn.execute(
        "SELECT * FROM waitlist WHERE session_id = ? AND status = 'waiting' ORDER BY created_at LIMIT ?",
        (session_id, free),
    ).fetchall():
        conn.execute(
            "UPDATE waitlist SET status = 'offered', offered_at = ?, offer_until = ?, updated_at = ? WHERE id = ?",
            (utc_text(moment), utc_text(until), now(), entry["id"]),
        )
        outbox.add(conn, "waitlist", {"entry_id": entry["id"]})
        audit.record(conn, "system", "waitlist.offered", session_id, entry=entry["id"], until=utc_text(until))
        made += 1
    return made


def close(conn: sqlite3.Connection, session_id: str) -> None:
    """The session was cancelled: the list ends (inside its transaction)."""
    conn.execute(
        "UPDATE waitlist SET status = 'closed', updated_at = ? WHERE session_id = ?"
        " AND status IN ('waiting', 'offered')",
        (now(), session_id),
    )


def sweep(conn: sqlite3.Connection, moment: datetime | None = None) -> int:
    """The worker: end lapsed offers, and offer any free places (more places, cancels, offers that
    lapsed). Returns how many offers it made."""
    moment = moment or datetime.now(UTC)
    made = 0
    with transaction(conn):
        lapsed = conn.execute(
            "SELECT id, session_id FROM waitlist WHERE status = 'offered' AND offer_until <= ?", (utc_text(moment),)
        ).fetchall()
        for entry in lapsed:
            conn.execute("UPDATE waitlist SET status = 'expired', updated_at = ? WHERE id = ?", (now(), entry["id"]))
        sessions = conn.execute(
            "SELECT DISTINCT session_id FROM waitlist WHERE status = 'waiting'"
        ).fetchall()  # fmt: skip
        for s in sessions:
            made += offer_next(conn, s["session_id"], moment)
    return made
