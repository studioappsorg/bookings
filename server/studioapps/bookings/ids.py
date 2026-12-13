"""
Bookings ·
server/studioapps/bookings/ids.py

Prefixed, time-sortable identifiers such as `usr_01JD0Q5V8Z3K2M4N6P7R8S9T0V` (studioapps.common.ids).

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

from typing import Final

from studioapps.common import ids

PREFIXES: Final = {
    "user": "usr",
    "schedule": "sch",
    "override": "ovr",
    "block": "blk",
    "type": "typ",
    "booking": "bkg",
    "customer": "cus",
    "calendar": "cal",
    "api_key": "key",
    "webhook": "whk",
    "room": "rom",
    "session": "ses",
    "timetable": "tmt",
    "waitlist": "wlt",
}


def new_id(kind: str) -> str:
    return ids.new_id(PREFIXES[kind])


def has_prefix(value: str, kind: str) -> bool:
    return ids.has_prefix(value, PREFIXES[kind])
