"""
Bookings ·
server/studioapps/bookings/api/organisation.py

/api/v1/organisation and /api/v1/audit:

the account's name, default time zone and booking-page branding; and the audit log.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import Field, field_validator

from .. import audit, store
from ..db import transaction
from ..deps import Db, OwnerPrincipal, UserPrincipal
from ..schemas import Strict
from .auth import check_zone

router = APIRouter(tags=["Organisation"])


class Organisation(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    time_zone: Annotated[str, Field(max_length=64)] = "UTC"
    accent: Annotated[str, Field(max_length=7)] = "#2f7a68"
    logo_url: Annotated[str, Field(max_length=500)] = ""
    website: Annotated[str, Field(max_length=500)] = ""
    week_starts: Annotated[int, Field(ge=1, le=7)] = 1
    time_format: Literal["24h", "12h"] = "24h"
    team_calendar: Literal["everyone", "own"] = "everyone"
    """Whether team members see everyone's bookings, classes and free times, or only their own.
    The owner and managers always see everyone's."""
    staff_one: Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[^<>{}]+$")] = "Team member"
    """What the business calls one of its staff: Instructor, Stylist, Practitioner…"""
    staff_many: Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[^<>{}]+$")] = "Team members"
    credit_cutoff: Annotated[int, Field(ge=0, le=60 * 24 * 7)] = 120
    waitlist_offer: Annotated[int, Field(ge=10, le=60 * 24 * 2)] = 120
    """Minutes someone on a waiting list has to take a place that came free (never past half the
    time left before the class)."""
    """Minutes before a class that needs a pack: cancelling earlier gives the class back; later
    (or not coming) uses it. Staff can give it back by hand."""

    @field_validator("staff_one", "staff_many")
    @classmethod
    def _word(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Say what you call your staff")
        return value[:1].upper() + value[1:]

    @field_validator("accent")
    @classmethod
    def _colour(cls, value: str) -> str:
        if not re.match(r"^#[0-9a-fA-F]{6}$", value):
            raise ValueError("Use a colour like #2f7a68")
        return value.lower()

    @field_validator("logo_url", "website")
    @classmethod
    def _url(cls, value: str) -> str:
        value = value.strip()
        if value and not value.startswith(("https://", "http://")):
            raise ValueError("Start the address with https://")
        return value


@router.get("/organisation", summary="The organisation's details")
def get_organisation(conn: Db, _: UserPrincipal) -> dict[str, Any]:
    return store.organisation(conn)


@router.put("/organisation", summary="Change the organisation's details")
def put_organisation(body: Organisation, conn: Db, person: OwnerPrincipal) -> dict[str, Any]:
    check_zone(body.time_zone)
    with transaction(conn):
        store.put(conn, "organisation", body.model_dump())
        audit.record(conn, person.actor, "organisation.changed", None, name=body.name)
    return store.organisation(conn)


@router.get("/audit", summary="The audit log, newest first")
def get_audit(
    conn: Db,
    _: OwnerPrincipal,
    target: str | None = None,
    before: int | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int | None, Query(ge=0, description="Instead of `before`: skip this many")] = None,
) -> dict[str, Any]:
    """With `offset`, numbered pages: the rows, and how many there are altogether (`total`)."""
    if offset is not None:
        rows = audit.recent(conn, target=target, limit=limit, offset=offset)
        return {"data": rows, "next_before": None, "total": audit.count(conn, target)}
    rows = audit.recent(conn, target=target, before=before, limit=limit)
    return {"data": rows, "next_before": rows[-1]["id"] if len(rows) == limit else None}
