"""
Bookings ·
server/studioapps/bookings/api/instructors.py

The Instructors view: who teaches what in a week, their hours this week and month, and the classes
that need cover. For the owner and managers, and for the team when they can see each other's
calendars (Settings > Organisation).

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from fastapi import APIRouter

from .. import instructors, store
from ..deps import Db, UserPrincipal
from ..errors import ProblemError

router = APIRouter(prefix="/instructors", tags=["Team"])


@router.get("", summary="Who teaches what this week")
def overview(conn: Db, person: UserPrincipal, week: date | None = None) -> dict[str, Any]:
    """`week`: any day in it (organisation time); this week if left out."""
    if not person.sees_team:
        raise ProblemError(403, "manager-only", "Only the owner or a manager can see this", None)
    zone = instructors._zone(conn)
    day = week or datetime.now(UTC).astimezone(zone).date()
    out = instructors.overview(conn, instructors.week_start(day))
    out["organisation"] = store.organisation(conn).get("name", "")
    return out
