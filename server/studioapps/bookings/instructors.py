"""
Bookings ·
server/studioapps/bookings/instructors.py

Keeping instructors told, whether or not they ever sign in.

- **Their calendar.** Everyone on the team has a private calendar feed (calendars.py) of the
  classes they teach and their own bookings. The owner or a manager can email it to them
  ("Send calendar link"): one tap on a phone subscribes, and it keeps itself up to date.
- **Emails when a class changes:** they're covering someone's class, the person they were
  covering for is back, a class moved, or it was cancelled. Not when they made the change
  themselves, and not if they've turned these emails off (`class_emails`).
- **A weekly email**, if they turn it on (`weekly_email`): next week's classes, with how many are
  booked, sent on Sunday afternoon in the organisation's time.
- **The Instructors view:** who teaches what in a week, their hours this week and month, and the
  classes that need cover.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from . import outbox, store
from .db import parse_utc, utc_text

WEEKLY_AT = time(16, 0)
"""Sunday afternoon, organisation time: next week's classes go out after this."""


def tell(conn: sqlite3.Connection, session_id: str, what: str, *, actor: str, old_user: str = "") -> None:
    """A class changed: queue emails to whoever it concerns (inside the transaction that changed
    it). `what`: 'cover' (`old_user` handed it over), 'moved' or 'cancelled'."""
    session = conn.execute("SELECT user_id FROM group_sessions WHERE id = ?", (session_id,)).fetchone()
    if session is None:
        return
    told = [session["user_id"]] + ([old_user] if what == "cover" and old_user else [])
    for user_id in told:
        if user_id == actor:
            continue  # they did it
        outbox.add(conn, "instructor", {"session_id": session_id, "what": what, "user_id": user_id,
                                        "old_user": old_user})  # fmt: skip


def _zone(conn: sqlite3.Connection, user: sqlite3.Row | None = None) -> ZoneInfo:
    for name in ((user["time_zone"] if user is not None else None), store.organisation(conn).get("time_zone")):
        try:
            if name:
                return ZoneInfo(name)
        except Exception:  # an unknown zone
            continue
    return ZoneInfo("UTC")


def clock(conn: sqlite3.Connection, moment: datetime) -> str:
    if store.organisation(conn).get("time_format") == "12h":
        return moment.strftime("%I:%M %p").lstrip("0").lower()
    return moment.strftime("%H:%M")


def change_email(conn: sqlite3.Connection, payload: dict[str, Any]) -> tuple[sqlite3.Row, str, str] | None:
    """(the instructor, subject, text) for a change, or None when there's nothing to send."""
    user = conn.execute(
        "SELECT * FROM users WHERE id = ? AND active = 1 AND class_emails = 1", (payload["user_id"],)
    ).fetchone()
    s = conn.execute(
        "SELECT s.*, r.name AS room_name, u.name AS teacher, (SELECT COUNT(*) FROM bookings b WHERE b.session_id = s.id"
        " AND b.status IN ('confirmed', 'pending')) AS booked FROM group_sessions s JOIN users u ON u.id = s.user_id"
        " LEFT JOIN rooms r ON r.id = s.room_id WHERE s.id = ?",
        (payload["session_id"],),
    ).fetchone()
    if user is None or s is None:
        return None
    zone = _zone(conn, user)
    start = parse_utc(s["start_utc"]).astimezone(zone)
    when = f"{start:%A} {start.day} {start:%B} at {clock(conn, start)}"
    where = f" in {s['room_name']}" if s["room_name"] else ""
    old = conn.execute("SELECT name FROM users WHERE id = ?", (payload.get("old_user") or "",)).fetchone()
    mine = s["user_id"] == user["id"]
    what = payload["what"]
    if what == "cover" and mine:
        subject = f"You're teaching {s['title']}, {start:%a} {start.day} {start:%b}"
        lead = f"You're now teaching {s['title']} on {when}{where}" + (f", covering for {old['name']}." if old else ".")
    elif what == "cover":
        subject = f"{s['teacher']} is teaching your {s['title']}, {start:%a} {start.day} {start:%b}"
        lead = f"{s['teacher']} is now teaching {s['title']} on {when}{where}, so it's off your schedule."
    elif what == "cancelled":
        subject = f"Cancelled: {s['title']}, {start:%a} {start.day} {start:%b}"
        lead = f"{s['title']} on {when}{where} is cancelled." + (
            f" The reason given: {s['cancel_reason']}" if s["cancel_reason"] else ""
        )
    elif what == "moved":
        subject = f"New time: {s['title']}, {start:%a} {start.day} {start:%b}"
        lead = f"{s['title']} has moved to {when}{where}."
    else:
        return None
    booked = "" if what == "cancelled" or not mine else f"\n\n{s['booked']} booked of {s['capacity']} places."
    org = store.organisation(conn)
    text = (
        f"Hello {user['name'] or 'there'},\n\n{lead}{booked}\n\nYour calendar link updates by itself.\n\n{org['name']}"
    )
    return user, subject, text


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def weekly_due(conn: sqlite3.Connection, moment: datetime | None = None) -> list[tuple[sqlite3.Row, date]]:
    """Who gets next week's email now: Sunday afternoon, once a week, if they asked for it."""
    zone = _zone(conn)
    local = (moment or datetime.now(UTC)).astimezone(zone)
    if local.weekday() != 6 or local.time() < WEEKLY_AT:
        return []
    monday = local.date() + timedelta(days=1)
    rows = conn.execute(
        "SELECT * FROM users WHERE active = 1 AND weekly_email = 1 AND (weekly_sent IS NULL OR weekly_sent < ?)",
        (monday.isoformat(),),
    ).fetchall()
    return [(r, monday) for r in rows]


def classes_of(conn: sqlite3.Connection, user_id: str | None, lo: datetime, hi: datetime) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT s.*, u.name AS teacher, r.name AS room_name, (SELECT COUNT(*) FROM bookings b WHERE b.session_id = s.id"
        " AND b.status IN ('confirmed', 'pending')) AS booked FROM group_sessions s JOIN users u ON u.id = s.user_id"
        " LEFT JOIN rooms r ON r.id = s.room_id WHERE s.status = 'scheduled' AND s.start_utc >= ? AND s.start_utc < ?"
        + (" AND s.user_id = ?" if user_id else "") + " ORDER BY s.start_utc",
        (utc_text(lo), utc_text(hi), *([user_id] if user_id else [])),
    ).fetchall()  # fmt: skip


def weekly_email(conn: sqlite3.Connection, user: sqlite3.Row, monday: date) -> tuple[str, str]:
    zone = _zone(conn, user)
    lo = datetime.combine(monday, time(0), zone)
    rows = classes_of(conn, user["id"], lo, lo + timedelta(days=7))
    org = store.organisation(conn)
    if rows:
        lines = []
        for s in rows:
            start = parse_utc(s["start_utc"]).astimezone(zone)
            room = f", {s['room_name']}" if s["room_name"] else ""
            lines.append(f"- {start:%a} {start.day} {start:%b}, {clock(conn, start)}: {s['title']}{room}"
                         f" ({s['booked']} of {s['capacity']} booked)")  # fmt: skip
        body = "Here's what you're teaching next week:\n\n" + "\n".join(lines)
    else:
        body = "You've no classes next week."
    subject = f"Your classes, week of {monday.day} {monday:%B}"
    return subject, f"Hello {user['name'] or 'there'},\n\n{body}\n\n{org['name']}"


def _signs_in(u: sqlite3.Row) -> bool:
    """Behind StudioHub: they have a hub sign-in. On its own: they have a password."""
    from .people import NO_LOCAL_PASSWORD

    return bool(u["hub_user_id"]) or (u["signs_in_with"] == "password" and u["password_hash"] != NO_LOCAL_PASSWORD)


def overview(conn: sqlite3.Connection, monday: date) -> dict[str, Any]:
    """The Instructors view for the week starting `monday` (organisation time)."""
    zone = _zone(conn)
    lo = datetime.combine(monday, time(0), zone)
    hi = lo + timedelta(days=7)
    month_lo = datetime.combine(monday.replace(day=1), time(0), zone)
    month_hi = datetime.combine((month_lo.date() + timedelta(days=32)).replace(day=1), time(0), zone)
    users = conn.execute("SELECT * FROM users WHERE active = 1 ORDER BY name").fetchall()
    week = classes_of(conn, None, lo, hi)
    month = classes_of(conn, None, month_lo, month_hi)

    def hours(rows: list[sqlite3.Row], user_id: str) -> float:
        seconds = sum((parse_utc(r["end_utc"]) - parse_utc(r["start_utc"])).total_seconds()
                      for r in rows if r["user_id"] == user_id)  # fmt: skip
        return round(seconds / 3600, 1)

    away = {
        r["id"]
        for r in conn.execute(
            "SELECT s.id FROM group_sessions s JOIN users u ON u.id = s.user_id WHERE s.status = 'scheduled'"
            " AND s.start_utc >= ? AND s.start_utc < ? AND (u.active = 0 OR EXISTS (SELECT 1 FROM blocks k"
            " WHERE k.user_id = s.user_id AND k.start_utc < s.end_utc AND k.end_utc > s.start_utc))",
            (utc_text(lo), utc_text(hi)),
        )
    }

    def item(r: sqlite3.Row) -> dict[str, Any]:
        return {"id": r["id"], "title": r["title"], "start_utc": r["start_utc"], "end_utc": r["end_utc"],
                "room": r["room_name"], "booked": r["booked"], "capacity": r["capacity"], "teacher": r["teacher"],
                "user_id": r["user_id"], "needs_cover": r["id"] in away}  # fmt: skip

    people = []
    for u in users:
        mine = [item(r) for r in week if r["user_id"] == u["id"]]
        people.append({"id": u["id"], "name": u["name"], "email": u["email"], "classes": mine,
                       "hours_week": hours(week, u["id"]), "hours_month": hours(month, u["id"]),
                       "weekly_email": bool(u["weekly_email"]), "class_emails": bool(u["class_emails"]),
                       "has_link": bool(u["feed_token"]), "role": u["role"],
                       "signs_in": _signs_in(u),
                       "invited": bool(u["invited_at"]) and not u["hub_user_id"]})  # fmt: skip
    return {
        "week": monday.isoformat(), "time_zone": str(zone), "month": f"{monday:%B}",
        "people": [p for p in people if p["classes"] or p["hours_month"]] + [
            p for p in people if not p["classes"] and not p["hours_month"]],
        "needs_cover": [item(r) for r in week if r["id"] in away],
    }  # fmt: skip
