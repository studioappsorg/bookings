"""
Bookings ·
server/studioapps/bookings/api/availability.py

/api/v1/availability:

working hours (named weekly schedules), date overrides and blocked periods (leave, holidays,
one-off blocks).

Everyone manages their own. The owner can manage anyone's, with `?user_id=`.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import itertools
import sqlite3
from datetime import date, datetime, timedelta
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query, Response
from pydantic import Field, model_validator

from .. import audit, availability
from ..db import now, parse_utc, transaction, utc_text
from ..deps import Db, Person, UserPrincipal
from ..errors import ProblemError, not_found
from ..ids import new_id
from ..schemas import Strict

router = APIRouter(prefix="/availability", tags=["Availability"])

Minutes = Annotated[int, Field(ge=0, le=1440)]


class HoursIn(Strict):
    weekday: Annotated[int, Field(ge=1, le=7)]
    start: Minutes
    end: Minutes

    @model_validator(mode="after")
    def _order(self) -> HoursIn:
        if self.end <= self.start:
            raise ValueError("Each period must end after it starts")
        return self


class ScheduleIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=100)]
    hours: Annotated[list[HoursIn], Field(max_length=100)]
    is_default: bool = False


class OverrideIn(Strict):
    day: date
    periods: Annotated[list[tuple[Minutes, Minutes]], Field(max_length=10)] = []
    """Leave empty for 'not working that day'."""
    note: Annotated[str, Field(max_length=200)] = ""


class BlockIn(Strict):
    """Local dates and times in the person's own time zone."""

    kind: Literal["block", "leave", "holiday"] = "block"
    all_day: bool = False
    start_date: date
    end_date: date | None = None
    """All-day blocks: the last day (inclusive). Defaults to the start date."""
    start_time: Annotated[str, Field(pattern=r"^\d{2}:\d{2}$")] | None = None
    end_time: Annotated[str, Field(pattern=r"^\d{2}:\d{2}$")] | None = None
    reason: Annotated[str, Field(max_length=200)] = ""


def whose(conn: sqlite3.Connection, person: Person, user_id: str | None, *, change: bool = True) -> sqlite3.Row:
    """The person whose availability this is: yourself, or someone else for the owner and managers
    (and, only to look at, for the team when the team calendar is on)."""
    target = user_id or person.id
    if target != person.id and not (person.manages or (not change and person.sees_team)):
        raise ProblemError(
            403, "manager-only", "Only the owner or a manager can change someone else's availability", None
        )
    row = conn.execute("SELECT * FROM users WHERE id = ?", (target,)).fetchone()
    if row is None:
        raise not_found("User", target)
    found: sqlite3.Row = row
    return found


def _overlaps(hours: list[HoursIn]) -> bool:
    by_day: dict[int, list[tuple[int, int]]] = {}
    for h in hours:
        by_day.setdefault(h.weekday, []).append((h.start, h.end))
    for periods in by_day.values():
        periods.sort()
        if any(b[0] < a[1] for a, b in itertools.pairwise(periods)):
            return True
    return False


def _schedule(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "is_default": bool(row["is_default"]),
        "hours": [
            {"weekday": r["weekday"], "start": r["start_min"], "end": r["end_min"]}
            for r in conn.execute(
                "SELECT * FROM schedule_hours WHERE schedule_id = ? ORDER BY weekday, start_min", (row["id"],)
            )
        ],
    }


def _owned_schedule(conn: sqlite3.Connection, user_id: str, schedule_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM schedules WHERE id = ? AND user_id = ?", (schedule_id, user_id)).fetchone()
    if row is None:
        raise not_found("Schedule", schedule_id)
    found: sqlite3.Row = row
    return found


@router.get("", summary="Someone's schedules, overrides and blocks")
def get_availability(
    conn: Db,
    person: UserPrincipal,
    user_id: str | None = None,
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    """Overrides and blocks from `start` (default: today) to `end` (default: a year on)."""
    user = whose(conn, person, user_id, change=False)
    zone = ZoneInfo(user["time_zone"])
    first = start or datetime.now(zone).date()
    last = end or first + timedelta(days=366)
    schedules = conn.execute(
        "SELECT * FROM schedules WHERE user_id = ? ORDER BY is_default DESC, name", (user["id"],)
    ).fetchall()
    overrides = conn.execute(
        "SELECT * FROM date_overrides WHERE user_id = ? AND day BETWEEN ? AND ? ORDER BY day, start_min",
        (user["id"], first.isoformat(), last.isoformat()),
    ).fetchall()
    lo = utc_text(datetime.combine(first, datetime.min.time(), zone))
    hi = utc_text(datetime.combine(last + timedelta(days=1), datetime.min.time(), zone))
    blocks = conn.execute(
        "SELECT * FROM blocks WHERE user_id = ? AND end_utc > ? AND start_utc < ? ORDER BY start_utc",
        (user["id"], lo, hi),
    ).fetchall()
    return {
        "user_id": user["id"],
        "time_zone": user["time_zone"],
        "daily_cap": user["daily_cap"],
        "schedules": [_schedule(conn, r) for r in schedules],
        "overrides": [
            {"id": r["id"], "day": r["day"], "start": r["start_min"], "end": r["end_min"], "note": r["note"]}
            for r in overrides
        ],
        "blocks": [_block(r, zone) for r in blocks],
    }


def _block(row: sqlite3.Row, zone: ZoneInfo) -> dict[str, Any]:
    start, end = parse_utc(row["start_utc"]).astimezone(zone), parse_utc(row["end_utc"]).astimezone(zone)
    return {
        "id": row["id"],
        "kind": row["kind"],
        "all_day": bool(row["all_day"]),
        "start_utc": row["start_utc"],
        "end_utc": row["end_utc"],
        "start_date": start.date().isoformat(),
        "end_date": (end - timedelta(seconds=1)).date().isoformat() if row["all_day"] else end.date().isoformat(),
        "start_time": start.strftime("%H:%M"),
        "end_time": end.strftime("%H:%M"),
        "reason": row["reason"],
    }


class DailyCap(Strict):
    daily_cap: Annotated[int, Field(ge=1, le=100)] | None


@router.put("/daily-cap", summary="Most bookings in a day, across all booking types")
def put_daily_cap(body: DailyCap, conn: Db, person: UserPrincipal, user_id: str | None = None) -> dict[str, Any]:
    user = whose(conn, person, user_id)
    with transaction(conn):
        conn.execute("UPDATE users SET daily_cap = ? WHERE id = ?", (body.daily_cap, user["id"]))
        audit.record(conn, person.actor, "availability.daily_cap", user["id"], daily_cap=body.daily_cap)
    return {"daily_cap": body.daily_cap}


def _write_hours(conn: sqlite3.Connection, schedule_id: str, hours: list[HoursIn]) -> None:
    conn.execute("DELETE FROM schedule_hours WHERE schedule_id = ?", (schedule_id,))
    conn.executemany(
        "INSERT INTO schedule_hours (schedule_id, weekday, start_min, end_min) VALUES (?, ?, ?, ?)",
        [(schedule_id, h.weekday, h.start, h.end) for h in hours],
    )


def _make_default(conn: sqlite3.Connection, user_id: str, schedule_id: str) -> None:
    conn.execute("UPDATE schedules SET is_default = 0 WHERE user_id = ?", (user_id,))
    conn.execute("UPDATE schedules SET is_default = 1 WHERE id = ?", (schedule_id,))


@router.post("/schedules", status_code=201, summary="Add a schedule")
def add_schedule(body: ScheduleIn, conn: Db, person: UserPrincipal, user_id: str | None = None) -> dict[str, Any]:
    user = whose(conn, person, user_id)
    if _overlaps(body.hours):
        raise ProblemError(422, "overlapping-hours", "Some periods overlap", "Join them into one period.")
    schedule_id = new_id("schedule")
    with transaction(conn):
        conn.execute(
            "INSERT INTO schedules (id, user_id, name, is_default, created_at) VALUES (?, ?, ?, 0, ?)",
            (schedule_id, user["id"], body.name, now()),
        )
        _write_hours(conn, schedule_id, body.hours)
        if body.is_default or not availability.default_schedule(conn, user["id"]):
            _make_default(conn, user["id"], schedule_id)
        audit.record(conn, person.actor, "schedule.added", schedule_id, user=user["id"], name=body.name)
    return _schedule(conn, _owned_schedule(conn, user["id"], schedule_id))


@router.put("/schedules/{schedule_id}", summary="Change a schedule")
def put_schedule(
    schedule_id: str, body: ScheduleIn, conn: Db, person: UserPrincipal, user_id: str | None = None
) -> dict[str, Any]:
    user = whose(conn, person, user_id)
    row = _owned_schedule(conn, user["id"], schedule_id)
    if _overlaps(body.hours):
        raise ProblemError(422, "overlapping-hours", "Some periods overlap", "Join them into one period.")
    if row["is_default"] and not body.is_default:
        raise ProblemError(409, "keep-a-default", "Make another schedule the default first", None)
    with transaction(conn):
        conn.execute("UPDATE schedules SET name = ? WHERE id = ?", (body.name, schedule_id))
        _write_hours(conn, schedule_id, body.hours)
        if body.is_default:
            _make_default(conn, user["id"], schedule_id)
        audit.record(conn, person.actor, "schedule.changed", schedule_id, user=user["id"], name=body.name)
    return _schedule(conn, _owned_schedule(conn, user["id"], schedule_id))


@router.delete("/schedules/{schedule_id}", status_code=204, summary="Remove a schedule")
def delete_schedule(schedule_id: str, conn: Db, person: UserPrincipal, user_id: str | None = None) -> Response:
    """Booking types using it go back to the default schedule."""
    user = whose(conn, person, user_id)
    row = _owned_schedule(conn, user["id"], schedule_id)
    if row["is_default"]:
        raise ProblemError(409, "default-schedule", "You can't remove your default schedule", None)
    with transaction(conn):
        conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
        audit.record(conn, person.actor, "schedule.removed", schedule_id, user=user["id"])
    return Response(status_code=204)


@router.put("/overrides/{day}", summary="Set the hours for one date")
def put_override(
    day: date, body: OverrideIn, conn: Db, person: UserPrincipal, user_id: str | None = None
) -> dict[str, Any]:
    """Replaces any hours already set for that date. No periods: not working."""
    user = whose(conn, person, user_id)
    if body.day != day:
        raise ProblemError(422, "day-mismatch", "The date in the address and the body differ", None)
    periods = sorted(body.periods)
    if any(b <= a for a, b in periods) or any(n[0] < p[1] for p, n in itertools.pairwise(periods)):
        raise ProblemError(422, "bad-periods", "Each period must end after it starts, without overlapping", None)
    with transaction(conn):
        conn.execute("DELETE FROM date_overrides WHERE user_id = ? AND day = ?", (user["id"], day.isoformat()))
        rows: list[tuple[Any, ...]] = [
            (new_id("override"), user["id"], day.isoformat(), a, b, body.note) for a, b in periods
        ]
        if not rows:
            rows = [(new_id("override"), user["id"], day.isoformat(), None, None, body.note)]
        conn.executemany(
            "INSERT INTO date_overrides (id, user_id, day, start_min, end_min, note) VALUES (?, ?, ?, ?, ?, ?)", rows
        )
        audit.record(conn, person.actor, "override.set", user["id"], day=day.isoformat(), periods=periods)
    return {"day": day.isoformat(), "periods": periods, "note": body.note}


@router.delete("/overrides/{day}", status_code=204, summary="Go back to the usual hours for a date")
def delete_override(day: date, conn: Db, person: UserPrincipal, user_id: str | None = None) -> Response:
    user = whose(conn, person, user_id)
    with transaction(conn):
        conn.execute("DELETE FROM date_overrides WHERE user_id = ? AND day = ?", (user["id"], day.isoformat()))
        audit.record(conn, person.actor, "override.removed", user["id"], day=day.isoformat())
    return Response(status_code=204)


def _block_times(body: BlockIn, zone: ZoneInfo) -> tuple[datetime, datetime]:
    if body.all_day:
        last = body.end_date or body.start_date
        start = datetime.combine(body.start_date, datetime.min.time(), zone)
        end = datetime.combine(last + timedelta(days=1), datetime.min.time(), zone)
    else:
        if not body.start_time or not body.end_time:
            raise ProblemError(422, "times-needed", "Give a start and end time, or make it all day", None)
        start = datetime.combine(body.start_date, datetime.strptime(body.start_time, "%H:%M").time(), zone)
        end = datetime.combine(body.end_date or body.start_date, datetime.strptime(body.end_time, "%H:%M").time(), zone)
    if end <= start:
        raise ProblemError(422, "bad-period", "The end must be after the start", None)
    return start, end


@router.post("/blocks", status_code=201, summary="Block out time (leave, a holiday, or a one-off)")
def add_block(body: BlockIn, conn: Db, person: UserPrincipal, user_id: str | None = None) -> dict[str, Any]:
    """Existing bookings in the period stay; they're listed in the answer as `clashes` so they
    can be moved."""
    user = whose(conn, person, user_id)
    zone = ZoneInfo(user["time_zone"])
    start, end = _block_times(body, zone)
    block_id = new_id("block")
    with transaction(conn):
        conn.execute(
            "INSERT INTO blocks (id, user_id, start_utc, end_utc, kind, all_day, reason, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (block_id, user["id"], utc_text(start), utc_text(end), body.kind, int(body.all_day), body.reason, now()),
        )
        audit.record(conn, person.actor, "block.added", block_id, user=user["id"], kind=body.kind)
    clashes = conn.execute(
        f"SELECT id, title, start_utc FROM bookings WHERE user_id = ? AND session_id IS NULL"
        f" AND {availability.HOLDS_TIME} AND start_utc < ? AND end_utc > ?"
        " UNION ALL SELECT id, title, start_utc FROM group_sessions WHERE user_id = ? AND status = 'scheduled'"
        " AND start_utc < ? AND end_utc > ? ORDER BY start_utc",
        (user["id"], utc_text(end), utc_text(start), user["id"], utc_text(end), utc_text(start)),
    ).fetchall()
    row = conn.execute("SELECT * FROM blocks WHERE id = ?", (block_id,)).fetchone()
    return {**_block(row, zone), "clashes": [dict(c) for c in clashes]}


@router.delete("/blocks/{block_id}", status_code=204, summary="Remove a blocked period")
def delete_block(block_id: str, conn: Db, person: UserPrincipal, user_id: str | None = None) -> Response:
    user = whose(conn, person, user_id)
    with transaction(conn):
        if not conn.execute("DELETE FROM blocks WHERE id = ? AND user_id = ?", (block_id, user["id"])).rowcount:
            raise not_found("Blocked period", block_id)
        audit.record(conn, person.actor, "block.removed", block_id, user=user["id"])
    return Response(status_code=204)


@router.get("/preview", summary="Free start times for a booking type")
def preview(
    conn: Db,
    person: UserPrincipal,
    type_id: str,
    start: date,
    days: Annotated[int, Query(ge=1, le=42)] = 7,
) -> dict[str, Any]:
    """What customers would see, in the type owner's time zone, ignoring minimum notice."""
    kind = conn.execute("SELECT * FROM booking_types WHERE id = ?", (type_id,)).fetchone()
    if kind is None:
        raise not_found("Booking type", type_id)
    user = whose(conn, person, kind["user_id"], change=False)
    zone = ZoneInfo(user["time_zone"])
    lo = datetime.combine(start, datetime.min.time(), zone)
    hi = lo + timedelta(days=days)
    slots = availability.free_times(conn, kind, user, lo, hi, parse_utc(utc_text(lo)) - timedelta(days=1))
    return {"time_zone": user["time_zone"], "slots": [utc_text(s) for s in slots]}
