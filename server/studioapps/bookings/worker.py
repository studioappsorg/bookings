"""
Bookings ·
server/studioapps/bookings/worker.py

The background worker: runs inside the server process, every few seconds, for every account.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from typing import Any

from fastapi import FastAPI

from . import audit, notify, outbox, tenancy
from .config import Settings
from .db import connect, transaction
from .errors import ProblemError

log = logging.getLogger("bookings")
INTERVAL = 5.0


def run_account(settings: Settings, account: str, transport: Any = None) -> dict[str, int]:
    """One pass of everything the worker does for one account. Returns counts, for tests."""
    conn = connect(tenancy.ready(settings, account))
    ctx = notify.Context(settings, account)
    counts = {"sent": 0, "failed": 0, "skipped": 0}
    try:
        for item in outbox.due(conn):
            try:
                result = handle(conn, ctx, item, transport)
            except ProblemError as problem:
                with transaction(conn):
                    outbox.failed(conn, item, f"{problem.title}. {problem.detail or ''}".strip())
                counts["failed"] += 1
                continue
            except Exception as error:  # an unexpected failure is retried like any other
                log.exception("Outbox item %s failed", item["id"])
                with transaction(conn):
                    outbox.failed(conn, item, f"{type(error).__name__}: {error}")
                counts["failed"] += 1
                continue
            with transaction(conn):
                outbox.done(conn, item["id"], "done" if result else "dropped")
            counts["sent" if result else "skipped"] += 1
        with transaction(conn):
            counts["trimmed"] = audit.trim(conn)
        counts.update(periodic(conn, settings, account, transport))
        return counts
    finally:
        conn.close()


def handle(conn: sqlite3.Connection, ctx: notify.Context, item: sqlite3.Row, transport: Any) -> bool:
    """Do one queued item. True when something was sent; False when there was nothing to do."""
    payload = json.loads(item["payload"])
    if item["kind"] == "notify":
        return notify.send(conn, ctx, item["booking_id"], payload["audience"], payload["event"])
    if item["kind"] == "reminder":
        booking = conn.execute("SELECT status, start_utc FROM bookings WHERE id = ?", (item["booking_id"],)).fetchone()
        if booking is None or booking["status"] != "confirmed" or booking["start_utc"] != payload["start_utc"]:
            return False  # cancelled or moved since (moving queues new reminders)
        return notify.send(conn, ctx, item["booking_id"], "customer", "reminder")
    if item["kind"] == "waitlist":
        return notify.send_offer(conn, ctx, payload["entry_id"])
    if item["kind"] == "instructor":
        return notify.send_instructor(conn, ctx, payload)
    from .integrations import deliver

    return deliver(conn, ctx, item, payload, transport)


def periodic(conn: sqlite3.Connection, settings: Settings, account: str, transport: Any) -> dict[str, int]:
    """Work that runs on a timer rather than from the outbox: reading connected calendars."""
    from . import calendars, credits, inbox_link, timetable, waitlist

    with transaction(conn):
        finished = credits.finished(conn)
    return {
        "places_offered": waitlist.sweep(conn),
        "weekly_emails": notify.send_weekly(conn, notify.Context(settings, account)),
        "calendars": calendars.refresh_due(conn, settings, transport),
        "sessions_made": timetable.fill_due(conn, f"{settings.data_dir}/{account}"),
        "classes_finished": finished,
        "classes_settled": credits.settle(conn, settings, account),
        **inbox_link.sync(conn, settings, account),
    }


def run_once(settings: Settings, transport: Any = None) -> dict[str, dict[str, int]]:
    accounts = tenancy.all_accounts(settings)
    if not settings.hosted and not settings.hub and settings.account not in accounts:
        accounts.append(settings.account)
    results = {}
    for account in accounts:
        try:
            results[account] = run_account(settings, account, transport)
        except Exception:  # one account's trouble mustn't stop the others
            log.exception("Background work failed for account %s", account)
    return results


async def run_forever(app: FastAPI) -> None:
    settings: Settings = app.state.settings
    while True:
        try:
            await asyncio.to_thread(run_once, settings, app.state.http_transport)
        except Exception:
            log.exception("Background worker pass failed")
        await asyncio.sleep(INTERVAL)
