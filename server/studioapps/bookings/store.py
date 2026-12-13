"""
Bookings ·
server/studioapps/bookings/store.py

Account settings (the `settings` table): one JSON value per key.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .db import now


def get(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return default if row is None else json.loads(row["value"])


def put(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)"
        " ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (key, json.dumps(value), now()),
    )


def forget(conn: sqlite3.Connection, key: str) -> None:
    conn.execute("DELETE FROM settings WHERE key = ?", (key,))


ORGANISATION_DEFAULTS: dict[str, Any] = {
    "name": "",
    "time_zone": "UTC",
    "accent": "#2f7a68",
    "logo_url": "",
    "website": "",
    "week_starts": 1,  # 1 Monday ... 7 Sunday
    "time_format": "24h",  # or "12h"
    "team_calendar": "everyone",  # the team see each other's calendars; or "own"
    "credit_cutoff": 120,  # minutes before a class: cancelling later uses the class from the pack
    "waitlist_offer": 120,  # minutes someone on a waiting list has to take a place that came free
    "staff_one": "Team member",  # what the business calls its staff: Instructor, Stylist, Practitioner…
    "staff_many": "Team members",
}


def organisation(conn: sqlite3.Connection) -> dict[str, Any]:
    saved = get(conn, "organisation", {}) or {}
    return {**ORGANISATION_DEFAULTS, **{k: v for k, v in saved.items() if k in ORGANISATION_DEFAULTS}}


def staff_word(conn: sqlite3.Connection, many: bool = False, lower: bool = True) -> str:
    """What the business calls its staff (Settings > Business): "team member", "stylists"…"""
    org = organisation(conn)
    word = str(org["staff_many" if many else "staff_one"] or ("Team members" if many else "Team member"))
    return word[:1].lower() + word[1:] if lower and not word[:2].isupper() else word
