"""
Bookings ·
server/studioapps/bookings/inbox_link.py

Inbox's calendars, behind StudioHub with Inbox (0.11 or later). Two ways:

- **Out**: each appointment someone takes and each class they teach goes on their Inbox calendar
  (*From Bookings*, read-only there), and comes off again when it's cancelled or someone else
  takes it. Bookings asks Inbox through the hub (`calendar.put`, `calendar.remove`), and keeps what
  it sent (`inbox_sent`) so only changes go again. The worker does it every few seconds; things
  that have simply passed stay on the calendar.
- **In**: when people are busy in their own Inbox calendars (`calendar.busy`), read every ten
  minutes into `inbox_busy`, which availability counts like a connected calendar. Times only.

Without the hub, or without Inbox there, nothing happens; when Inbox doesn't answer, the worker
waits ten minutes and tries again, losing nothing.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from . import credits
from .config import Settings
from .db import now, parse_utc, transaction, utc_text

log = logging.getLogger("bookings.inbox")

TIMEOUT = 15
ASK: Any = None
"""Tests: a function(url, json=..., headers=..., timeout=...) returning a response-like object."""

LOOK_AHEAD = timedelta(days=120)
LOOK_BACK = timedelta(days=1)
BUSY_EVERY = timedelta(minutes=10)
WAIT = timedelta(minutes=10)
PER_PASS = 100
"""The most calendar changes sent in one pass of the worker; the rest go in the next."""


class NotThere(Exception):
    """Inbox isn't installed, isn't answering, or doesn't answer these yet."""


def active(settings: Settings | None) -> bool:
    return credits.active(settings)


def ask(settings: Settings, account: str, name: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Ask Inbox (through the hub). Returns (status, answer); raises NotThere when there's no
    Inbox to ask, or no answer."""
    from urllib.parse import quote

    import httpx

    from .hub import SLUG

    post = ASK or httpx.post
    url = f"{settings.hub_url}/_hub/api/apps/{SLUG}/accounts/{quote(account)}/ask/inbox/{name}"
    try:
        reply = post(url, json=body, headers={"Authorization": f"Bearer {settings.app_credential}"}, timeout=TIMEOUT)
    except httpx.HTTPError as error:
        raise NotThere(str(error)[:200]) from None
    try:
        answer = reply.json() if reply.content else {}
    except ValueError:
        answer = {}
    answer = answer if isinstance(answer, dict) else {}
    kind = str(answer.get("type") or "")
    if reply.status_code >= 500 or reply.status_code in (401, 403):
        raise NotThere(str(answer.get("title") or f"StudioHub said {reply.status_code}"))
    if reply.status_code == 404 and not kind.endswith("/no-mailbox"):
        raise NotThere(str(answer.get("title") or "No Inbox here"))
    return reply.status_code, answer


# --------------------------------------------------------------------------- out: onto calendars


def _place(kind: str, value: str, room: str | None) -> str:
    """Where, as the calendar shows it: the room, the address, a phone call, or the video link."""
    if room:
        return room
    if kind == "phone":
        return f"Phone call {value}".strip()
    return value


def wanted(conn: sqlite3.Connection, moment: datetime) -> dict[str, tuple[str, dict[str, Any]]]:
    """ref → (whose calendar, what goes on it), for everything that should be there now."""
    lo, hi = utc_text(moment - LOOK_BACK), utc_text(moment + LOOK_AHEAD)
    out: dict[str, tuple[str, dict[str, Any]]] = {}
    for r in conn.execute(
        "SELECT b.id, b.title, b.start_utc, b.end_utc, b.status, b.location_kind, b.location_value,"
        " b.staff_notes, u.email, c.name AS customer FROM bookings b JOIN users u ON u.id = b.user_id"
        " JOIN customers c ON c.id = b.customer_id"
        " WHERE b.session_id IS NULL AND b.status IN ('confirmed', 'pending') AND b.end_utc > ? AND b.start_utc < ?",
        (lo, hi),
    ):
        title = f"{r['title']} with {r['customer']}"
        out[r["id"]] = (str(r["email"]).lower(), {
            "title": f"Not confirmed yet: {title}" if r["status"] == "pending" else title,
            "start": r["start_utc"], "end": r["end_utc"],
            "location": _place(r["location_kind"], r["location_value"], None),
            "notes": r["staff_notes"],
        })  # fmt: skip
    for r in conn.execute(
        "SELECT s.id, s.title, s.start_utc, s.end_utc, s.location_kind, s.location_value, s.note, u.email,"
        " r.name AS room FROM group_sessions s JOIN users u ON u.id = s.user_id"
        " LEFT JOIN rooms r ON r.id = s.room_id"
        " WHERE s.status = 'scheduled' AND s.end_utc > ? AND s.start_utc < ?",
        (lo, hi),
    ):
        out[r["id"]] = (str(r["email"]).lower(), {
            "title": f"Teaching: {r['title']}", "start": r["start_utc"], "end": r["end_utc"],
            "location": _place(r["location_kind"], r["location_value"], r["room"]), "notes": r["note"],
        })  # fmt: skip
    return out


def _fingerprint(email: str, what: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps([email, what], sort_keys=True).encode()).hexdigest()


def _still_there(conn: sqlite3.Connection, ref: str, lo: str) -> bool:
    """It hasn't been cancelled or moved to someone else: it's just in the past now."""
    row = conn.execute(
        "SELECT end_utc FROM bookings WHERE id = ? AND status IN ('confirmed', 'pending', 'no_show')"
        " UNION ALL SELECT end_utc FROM group_sessions WHERE id = ? AND status = 'scheduled'",
        (ref, ref),
    ).fetchone()
    return bool(row and row["end_utc"] <= lo)


def push(conn: sqlite3.Connection, settings: Settings, account: str, moment: datetime | None = None) -> int:
    """Send what changed. Returns how many calendar changes went. Raises NotThere."""
    moment = moment or datetime.now(UTC)
    want = wanted(conn, moment)
    have = {r["ref"]: r for r in conn.execute("SELECT * FROM inbox_sent")}
    sent = 0
    for ref, (email, what) in want.items():
        if sent >= PER_PASS:
            return sent
        fingerprint = _fingerprint(email, what)
        before = have.get(ref)
        if before is not None and before["fingerprint"] == fingerprint:
            continue
        if before is not None and before["email"] != email:  # someone else takes it now
            ask(settings, account, "calendar.remove", {"email": before["email"], "ref": ref})
        ask(settings, account, "calendar.put", {"email": email, "ref": ref, **what})
        sent += 1
        with transaction(conn):
            conn.execute(
                "INSERT INTO inbox_sent (ref, email, fingerprint, sent_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (ref) DO UPDATE SET email = excluded.email, fingerprint = excluded.fingerprint,"
                " sent_at = excluded.sent_at",
                (ref, email, fingerprint, now()),
            )
    lo = utc_text(moment - LOOK_BACK)
    for ref, row in have.items():
        if ref in want:
            continue
        if not _still_there(conn, ref, lo):
            if sent >= PER_PASS:
                return sent
            ask(settings, account, "calendar.remove", {"email": row["email"], "ref": ref})
            sent += 1
        with transaction(conn):
            conn.execute("DELETE FROM inbox_sent WHERE ref = ?", (ref,))
    return sent


# --------------------------------------------------------------------------- in: busy times


def refresh_busy(conn: sqlite3.Connection, settings: Settings, account: str, moment: datetime | None = None) -> int:
    """Read when everyone is busy in Inbox. Returns how many busy times were found."""
    moment = moment or datetime.now(UTC)
    people = conn.execute("SELECT id, email, time_zone FROM users WHERE active = 1").fetchall()
    found = 0
    for start in range(0, len(people), 50):
        group = people[start : start + 50]
        _status, answer = ask(settings, account, "calendar.busy", {
            "people": [{"email": p["email"], "tz": p["time_zone"] or "UTC"} for p in group],
            "start": utc_text(moment - LOOK_BACK), "end": utc_text(moment + LOOK_AHEAD),
        })  # fmt: skip
        busy = answer.get("busy") or {}
        with transaction(conn):
            for p in group:
                conn.execute("DELETE FROM inbox_busy WHERE user_id = ?", (p["id"],))
                times = busy.get(p["email"]) or []
                rows = []
                for t in times:
                    try:
                        a, b = parse_utc(str(t["start"])), parse_utc(str(t["end"]))
                    except (KeyError, TypeError, ValueError):
                        continue
                    if b > a:
                        rows.append((p["id"], utc_text(a), utc_text(b)))
                conn.executemany("INSERT INTO inbox_busy (user_id, start_utc, end_utc) VALUES (?, ?, ?)", rows)
                found += len(rows)
    return found


# --------------------------------------------------------------------------- the worker


def _state(conn: sqlite3.Connection) -> sqlite3.Row:
    with transaction(conn):
        conn.execute("INSERT OR IGNORE INTO inbox_state (id) VALUES (1)")
    row: sqlite3.Row = conn.execute("SELECT * FROM inbox_state WHERE id = 1").fetchone()
    return row


def sync(conn: sqlite3.Connection, settings: Settings, account: str, moment: datetime | None = None) -> dict[str, int]:
    """One pass: send what changed, and every ten minutes read busy times."""
    if not active(settings):
        return {}
    moment = moment or datetime.now(UTC)
    state = _state(conn)
    if state["wait_until"] and parse_utc(state["wait_until"]) > moment:
        return {}
    counts = {"calendar_changes": 0, "busy_times": 0}
    try:
        counts["calendar_changes"] = push(conn, settings, account, moment)
        if not state["busy_at"] or parse_utc(state["busy_at"]) + BUSY_EVERY <= moment:
            counts["busy_times"] = refresh_busy(conn, settings, account, moment)
            with transaction(conn):
                conn.execute("UPDATE inbox_state SET busy_at = ?, last_error = '' WHERE id = 1", (utc_text(moment),))
    except NotThere as why:
        with transaction(conn):
            conn.execute(
                "UPDATE inbox_state SET wait_until = ?, last_error = ? WHERE id = 1",
                (utc_text(moment + WAIT), str(why)[:300]),
            )
        return counts
    if state["wait_until"]:
        with transaction(conn):
            conn.execute("UPDATE inbox_state SET wait_until = NULL WHERE id = 1")
    return counts
