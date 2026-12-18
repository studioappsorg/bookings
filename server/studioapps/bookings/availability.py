"""
Bookings ·
server/studioapps/bookings/availability.py

Between the database and the scheduling engine: loads someone's hours, exceptions and what's
already booked into the engine's terms, and works out free times for a booking type.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from . import engine
from .db import now, parse_utc, utc_text
from .ids import new_id

DEFAULT_HOURS = [(d, 9 * 60, 17 * 60) for d in range(1, 6)]
"""Monday to Friday, 9 to 5: what a new person starts with."""

HOLDS_TIME = "status NOT IN ('cancelled', 'declined')"
"""Bookings in these statuses keep their time taken (the same rule as the overlap trigger)."""


def create_default_schedule(conn: sqlite3.Connection, user_id: str) -> str:
    schedule_id = new_id("schedule")
    conn.execute(
        "INSERT INTO schedules (id, user_id, name, is_default, created_at) VALUES (?, ?, 'Working hours', 1, ?)",
        (schedule_id, user_id, now()),
    )
    conn.executemany(
        "INSERT INTO schedule_hours (schedule_id, weekday, start_min, end_min) VALUES (?, ?, ?, ?)",
        [(schedule_id, d, a, b) for d, a, b in DEFAULT_HOURS],
    )
    return schedule_id


def default_schedule(conn: sqlite3.Connection, user_id: str) -> str | None:
    row = conn.execute("SELECT id FROM schedules WHERE user_id = ? AND is_default = 1", (user_id,)).fetchone()
    return row["id"] if row else None


def weekly(conn: sqlite3.Connection, schedule_id: str) -> dict[int, list[engine.Interval]]:
    hours: dict[int, list[engine.Interval]] = {}
    for row in conn.execute(
        "SELECT weekday, start_min, end_min FROM schedule_hours WHERE schedule_id = ? ORDER BY weekday, start_min",
        (schedule_id,),
    ):
        hours.setdefault(row["weekday"], []).append((row["start_min"], row["end_min"]))
    return hours


def overrides(conn: sqlite3.Connection, user_id: str, first: date, last: date) -> dict[date, list[engine.Interval]]:
    days: dict[date, list[engine.Interval]] = {}
    for row in conn.execute(
        "SELECT day, start_min, end_min FROM date_overrides WHERE user_id = ? AND day BETWEEN ? AND ? ORDER BY day",
        (user_id, first.isoformat(), last.isoformat()),
    ):
        intervals = days.setdefault(date.fromisoformat(row["day"]), [])
        if row["start_min"] is not None:
            intervals.append((row["start_min"], row["end_min"]))
    return days


def rules_for(
    conn: sqlite3.Connection, user: sqlite3.Row, schedule_id: str | None, start: datetime, end: datetime
) -> engine.Rules:
    schedule = schedule_id or default_schedule(conn, user["id"])
    hours = weekly(conn, schedule) if schedule else {}
    first, last = (start - timedelta(days=2)).date(), (end + timedelta(days=2)).date()
    return engine.Rules(user["time_zone"], hours, overrides(conn, user["id"], first, last))


def busy_for(
    conn: sqlite3.Connection, user_id: str, start: datetime, end: datetime, *, exclude: str | None = None
) -> list[engine.Busy]:
    """Everything that takes up this person's time around `start`-`end`: their bookings (with
    buffers), blocked periods and events from their connected calendars."""
    lo, hi = utc_text(start - timedelta(days=1)), utc_text(end + timedelta(days=1))
    busy = [
        engine.Busy(
            parse_utc(r["start_utc"]),
            parse_utc(r["end_utc"]),
            r["buffer_before"],
            r["buffer_after"],
            r["type_id"],
            counts=True,
        )
        for r in conn.execute(
            f"SELECT start_utc, end_utc, buffer_before, buffer_after, type_id FROM bookings"
            f" WHERE user_id = ? AND session_id IS NULL AND {HOLDS_TIME} AND start_utc < ? AND end_utc > ? AND id != ?",
            (user_id, hi, lo, exclude or ""),
        )
    ]
    # Sessions they run (places in them take nobody's time).
    busy += [
        engine.Busy(parse_utc(r["start_utc"]), parse_utc(r["end_utc"]))
        for r in conn.execute(
            "SELECT start_utc, end_utc FROM group_sessions WHERE user_id = ? AND status = 'scheduled'"
            " AND start_utc < ? AND end_utc > ?",
            (user_id, hi, lo),
        )
    ]
    busy += [
        engine.Busy(parse_utc(r["start_utc"]), parse_utc(r["end_utc"]))
        for r in conn.execute(
            "SELECT start_utc, end_utc FROM blocks WHERE user_id = ? AND start_utc < ? AND end_utc > ?",
            (user_id, hi, lo),
        )
    ]
    if _has_table(conn, "busy_times"):
        busy += [
            engine.Busy(parse_utc(r["start_utc"]), parse_utc(r["end_utc"]))
            for r in conn.execute(
                "SELECT b.start_utc, b.end_utc FROM busy_times b JOIN calendar_sources c ON c.id = b.source_id"
                " WHERE c.user_id = ? AND c.active = 1 AND b.start_utc < ? AND b.end_utc > ?",
                (user_id, hi, lo),
            )
        ]
    if _has_table(conn, "inbox_busy"):  # their own Inbox calendar, behind StudioHub (inbox_link.py)
        busy += [
            engine.Busy(parse_utc(r["start_utc"]), parse_utc(r["end_utc"]))
            for r in conn.execute(
                "SELECT start_utc, end_utc FROM inbox_busy WHERE user_id = ? AND start_utc < ? AND end_utc > ?",
                (user_id, hi, lo),
            )
        ]
    return busy


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone())


def limits_for(kind: sqlite3.Row | dict[str, Any], user: sqlite3.Row, duration: int | None = None) -> engine.Limits:
    return engine.Limits(
        duration=duration or kind["duration"],
        interval=kind["slot_interval"],
        before=kind["buffer_before"],
        after=kind["buffer_after"],
        min_notice=kind["min_notice"],
        max_days_ahead=kind["max_days_ahead"],
        daily_cap=kind["daily_cap"],
        user_daily_cap=user["daily_cap"],
        type_id=kind["id"],
    )


def free_times(
    conn: sqlite3.Connection,
    kind: sqlite3.Row,
    user: sqlite3.Row,
    start: datetime,
    end: datetime,
    moment: datetime,
    *,
    duration: int | None = None,
    exclude: str | None = None,
) -> list[datetime]:
    """Free start times for this booking type between `start` and `end`, as of `moment`.
    `exclude` leaves one booking out (the one being moved, when rescheduling)."""
    rules = rules_for(conn, user, kind["schedule_id"], start, end)
    busy = busy_for(conn, user["id"], start, end, exclude=exclude)
    return engine.available(rules, busy, limits_for(kind, user, duration), start, end, moment)


def is_free(
    conn: sqlite3.Connection,
    kind: sqlite3.Row,
    user: sqlite3.Row,
    start: datetime,
    moment: datetime,
    *,
    duration: int | None = None,
    exclude: str | None = None,
) -> bool:
    day = timedelta(days=1)
    rules = rules_for(conn, user, kind["schedule_id"], start - day, start + day)
    busy = busy_for(conn, user["id"], start - day, start + day, exclude=exclude)
    return engine.is_available(rules, busy, limits_for(kind, user, duration), start, moment)
