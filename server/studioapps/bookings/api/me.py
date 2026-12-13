"""
Bookings ·
server/studioapps/bookings/api/me.py

/api/v1/me:

your own name, booking address (slug) and time zone.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import Field

from .. import audit, people
from ..db import transaction
from ..deps import AppSettings, Db, SignedIn
from ..errors import ProblemError
from ..schemas import Strict
from .auth import check_zone

router = APIRouter(prefix="/me", tags=["My account"])


class Profile(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    slug: Annotated[str, Field(min_length=1, max_length=40)] | None = None
    time_zone: Annotated[str, Field(max_length=64)] | None = None
    class_emails: bool | None = None
    """Email me when a class of mine changes (cover, a new time, cancelled)."""
    weekly_email: bool | None = None
    """Email me next week's classes on Sunday afternoon."""


@router.get("", summary="Your profile")
def get_me(conn: Db, person: SignedIn) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM users WHERE id = ?", (person.id,)).fetchone()
    return people.public_user(row)


@router.patch("", summary="Change your name, booking address or time zone")
def update_me(body: Profile, conn: Db, person: SignedIn, settings: AppSettings) -> dict[str, Any]:
    changes = body.model_dump(exclude_none=True)
    if settings.hub and changes.pop("name", person.name) != person.name:
        raise ProblemError(409, "managed-by-studiohub", "Your name is kept in StudioHub", "Change it there.")
    if "time_zone" in changes:
        check_zone(changes["time_zone"])
    if "slug" in changes:
        slug = people.slugify(changes["slug"])
        if not slug or slug != changes["slug"].strip().lower():
            raise ProblemError(
                422, "bad-slug", "Use letters, numbers and hyphens", f"For example: {slug or 'jane-smith'}"
            )
        taken = conn.execute("SELECT 1 FROM users WHERE slug = ? AND id != ?", (slug, person.id)).fetchone()
        if taken:
            raise ProblemError(409, "slug-taken", "That address is taken", "Choose another.")
        changes["slug"] = slug
    with transaction(conn):
        for key, value in changes.items():
            conn.execute(
                f"UPDATE users SET {key} = ? WHERE id = ?",
                (int(value) if isinstance(value, bool) else value, person.id),
            )
        if changes:
            audit.record(conn, person.id, "profile.changed", person.id, **changes)
    return get_me(conn, person)
