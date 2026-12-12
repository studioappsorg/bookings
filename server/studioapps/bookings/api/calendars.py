"""
Bookings ·
server/studioapps/bookings/api/calendars.py

/api/v1/calendars: connected calendars (busy times in) and private feeds (bookings out).

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import contextlib
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request, Response
from pydantic import Field

from .. import audit, calendars, ics, netguard, secretbox, store
from ..db import now, transaction, utc_text
from ..deps import Account, Db, UserPrincipal
from ..errors import ProblemError, not_found
from ..ids import new_id
from ..schemas import Strict
from .availability import whose

router = APIRouter(tags=["Calendars"])

ORG_FEED_KEY = "org_feed_token"


class SourceIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=100)]
    kind: Literal["ics", "caldav"] = "ics"
    url: Annotated[str, Field(min_length=8, max_length=2000)]
    username: Annotated[str, Field(max_length=200)] = ""
    password: Annotated[str, Field(max_length=500)] = ""


def _source(row: sqlite3.Row) -> dict[str, Any]:
    return {
        k: row[k]
        for k in ("id", "user_id", "name", "kind", "url", "username", "last_synced_at", "last_error", "events")
    } | {"active": bool(row["active"]), "has_password": bool(row["password_enc"])}


@router.get("/calendars", summary="Someone's connected calendars")
def list_sources(conn: Db, person: UserPrincipal, user_id: str | None = None) -> dict[str, Any]:
    user = whose(conn, person, user_id)
    rows = conn.execute("SELECT * FROM calendar_sources WHERE user_id = ? ORDER BY created_at", (user["id"],))
    return {"data": [_source(r) for r in rows]}


@router.post("/calendars", status_code=201, summary="Connect a calendar")
def add_source(
    body: SourceIn, request: Request, conn: Db, person: UserPrincipal, user_id: str | None = None
) -> dict[str, Any]:
    """Read straight away, so a wrong address or password shows now rather than later."""
    user = whose(conn, person, user_id)
    try:
        url = calendars.normalise_url(body.url)
    except calendars.CalendarError as error:
        raise ProblemError(422, "bad-calendar", str(error), None) from None
    if body.kind == "caldav" and not body.username:
        raise ProblemError(422, "login-needed", "CalDAV calendars need a username and password", None)
    source_id = new_id("calendar")
    settings = request.app.state.settings
    netguard.check(settings, url)
    with transaction(conn):
        conn.execute(
            "INSERT INTO calendar_sources (id, user_id, name, kind, url, username, password_enc, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                source_id, user["id"], body.name, body.kind, url, body.username,
                secretbox.encrypt(settings, body.password) if body.password else "", now(),
            ),
        )  # fmt: skip
        audit.record(conn, person.actor, "calendar.connected", source_id, user=user["id"], kind=body.kind)
    try:
        calendars.refresh(conn, settings, source_id, request.app.state.http_transport)
    except calendars.CalendarError as error:
        with transaction(conn):
            conn.execute("DELETE FROM calendar_sources WHERE id = ?", (source_id,))
        raise ProblemError(422, "bad-calendar", "That calendar couldn't be read", str(error)) from None
    return _source(conn.execute("SELECT * FROM calendar_sources WHERE id = ?", (source_id,)).fetchone())


def _owned(conn: sqlite3.Connection, person: Any, source_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM calendar_sources WHERE id = ?", (source_id,)).fetchone()
    if row is None or (row["user_id"] != person.id and not person.is_owner):
        raise not_found("Calendar", source_id)
    found: sqlite3.Row = row
    return found


@router.post("/calendars/{source_id}/refresh", summary="Read a calendar again now")
def refresh_source(source_id: str, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    _owned(conn, person, source_id)
    with contextlib.suppress(calendars.CalendarError):  # recorded on the calendar as last_error
        calendars.refresh(conn, request.app.state.settings, source_id, request.app.state.http_transport)
    return _source(conn.execute("SELECT * FROM calendar_sources WHERE id = ?", (source_id,)).fetchone())


@router.delete("/calendars/{source_id}", status_code=204, summary="Disconnect a calendar")
def delete_source(source_id: str, conn: Db, person: UserPrincipal) -> Response:
    _owned(conn, person, source_id)
    with transaction(conn):
        conn.execute("DELETE FROM calendar_sources WHERE id = ?", (source_id,))
        audit.record(conn, person.actor, "calendar.disconnected", source_id)
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Feeds: bookings out, to subscribe to in any calendar app


def _feed_url(request: Request, account: str, token: str) -> str:
    return f"{request.app.state.settings.public_url(account)}/api/v1/feeds/{token}.ics"


@router.get("/calendars/feed", summary="Your private calendar feed address")
def my_feed(
    request: Request, conn: Db, account: Account, person: UserPrincipal, everyone: bool = False
) -> dict[str, Any]:
    """`everyone=true` (the owner and managers): the whole team's bookings in one feed."""
    if everyone:
        if not person.manages:
            raise ProblemError(403, "manager-only", "Only the owner or a manager can see everyone's feed", None)
        token = store.get(conn, ORG_FEED_KEY)
        if not token:
            token = "org_" + secrets.token_urlsafe(24)
            with transaction(conn):
                store.put(conn, ORG_FEED_KEY, token)
        return {"url": _feed_url(request, account, token)}
    row = conn.execute("SELECT feed_token FROM users WHERE id = ?", (person.id,)).fetchone()
    token = row["feed_token"] if row else None
    if not token:
        token = secrets.token_urlsafe(24)
        with transaction(conn):
            conn.execute("UPDATE users SET feed_token = ? WHERE id = ?", (token, person.id))
    return {"url": _feed_url(request, account, token)}


@router.post("/calendars/feed/reset", summary="Make a new feed address (the old one stops working)")
def reset_feed(
    request: Request, conn: Db, account: Account, person: UserPrincipal, everyone: bool = False
) -> dict[str, Any]:
    with transaction(conn):
        if everyone:
            if not person.manages:
                raise ProblemError(403, "manager-only", "Only the owner or a manager can do this", None)
            store.put(conn, ORG_FEED_KEY, "org_" + secrets.token_urlsafe(24))
        else:
            conn.execute("UPDATE users SET feed_token = ? WHERE id = ?", (secrets.token_urlsafe(24), person.id))
        audit.record(conn, person.actor, "feed.reset", None, everyone=everyone)
    return my_feed(request, conn, account, person, everyone)


@router.get("/feeds/{name}", summary="A calendar feed (no login: the address is the key)", tags=["Booking pages"])
def feed(name: str, request: Request, conn: Db, account: Account) -> Response:
    token = name.removesuffix(".ics")
    where, args = "", []
    title = "Bookings"
    org_token = store.get(conn, ORG_FEED_KEY)
    if org_token and secrets.compare_digest(token, org_token):
        title = store.organisation(conn)["name"] or title
    else:
        user = conn.execute("SELECT id, name FROM users WHERE feed_token = ? AND active = 1", (token,)).fetchone()
        if user is None or not token:
            raise ProblemError(404, "not-found", "No such feed", None)
        where, args = " AND b.user_id = ?", [user["id"]]
        title = f"{user['name']}: bookings"
    lo = utc_text(datetime.now(UTC) - timedelta(days=60))
    hi = utc_text(datetime.now(UTC) + timedelta(days=400))
    rows = conn.execute(
        "SELECT b.*, c.name AS customer_name, u.name AS user_name FROM bookings b"
        " JOIN customers c ON c.id = b.customer_id JOIN users u ON u.id = b.user_id"
        f" WHERE b.status IN ('confirmed', 'pending') AND b.session_id IS NULL"
        f" AND b.start_utc >= ? AND b.start_utc < ?{where}",
        [lo, hi, *args],
    ).fetchall()
    # Group sessions: one event each, with how many are booked (not one per person).
    groups = conn.execute(
        "SELECT s.*, u.name AS user_name, (SELECT COUNT(*) FROM bookings p WHERE p.session_id = s.id"
        " AND p.status NOT IN ('cancelled', 'declined')) AS booked FROM group_sessions s"
        " JOIN users u ON u.id = s.user_id"
        f" WHERE s.status = 'scheduled' AND s.start_utc >= ? AND s.start_utc < ?{where.replace('b.', 's.')}",
        [lo, hi, *args],
    ).fetchall()
    base = request.app.state.settings.public_url(account)
    domain = base.split("//", 1)[-1].split("/", 1)[0].split(":", 1)[0]
    events = [
        ics.from_booking(
            dict(r),
            domain=domain,
            summary=f"{r['title']}: {r['customer_name']}" + (" (to approve)" if r["status"] == "pending" else ""),
            description=f"With {r['user_name']}\n{base}/bookings/{r['id']}",
            url=f"{base}/bookings/{r['id']}",
        )
        for r in rows
    ]
    events += [
        ics.from_booking(
            {**dict(r), "status": "confirmed"},
            domain=domain,
            summary=f"{r['title']} ({r['booked']}/{r['capacity']})",
            description=f"With {r['user_name']}\n{base}/sessions/{r['id']}",
            url=f"{base}/sessions/{r['id']}",
        )
        for r in groups
    ]
    return Response(
        ics.calendar(events, name=title, method=None),
        media_type="text/calendar; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )
