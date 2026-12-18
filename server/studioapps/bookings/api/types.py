"""
Bookings ·
server/studioapps/bookings/api/types.py

/api/v1/types:

booking types: what customers can book (name, length, where it happens, notice, buffers,
limits, questions). Each belongs to one person. Everyone manages their own; the owner manages
anyone's.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Response
from pydantic import Field, field_validator, model_validator

from .. import audit, people
from ..db import now, transaction, utc_text
from ..deps import Db, Person, UserPrincipal
from ..errors import ProblemError, not_found
from ..ids import new_id
from ..schemas import Strict
from .availability import whose

router = APIRouter(prefix="/types", tags=["Booking types"])

LocationKind = Literal["in_person", "phone", "jitsi", "url", "ask"]
QuestionKind = Literal["text", "long_text", "choice", "checkbox", "phone", "date", "time"]


class Question(Strict):
    id: Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_-]+$")]
    label: Annotated[str, Field(min_length=1, max_length=200)]
    kind: QuestionKind = "text"
    required: bool = False
    options: Annotated[list[Annotated[str, Field(max_length=100)]], Field(max_length=30)] = []
    help: Annotated[str, Field(max_length=300)] = ""

    @model_validator(mode="after")
    def _choices(self) -> Question:
        if self.kind == "choice" and len(self.options) < 2:
            raise ValueError(f"“{self.label}” needs at least two choices")
        return self


class TypeIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    slug: Annotated[str, Field(max_length=60)] = ""
    description: Annotated[str, Field(max_length=2000)] = ""
    colour: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] = "#2f7a68"
    duration: Annotated[int, Field(ge=5, le=720)] = 30
    durations: Annotated[list[Annotated[int, Field(ge=5, le=720)]], Field(max_length=8)] = []
    location_kind: LocationKind = "in_person"
    location_value: Annotated[str, Field(max_length=500)] = ""
    phone_direction: Literal["we_call", "they_call"] = "we_call"
    buffer_before: Annotated[int, Field(ge=0, le=240)] = 0
    buffer_after: Annotated[int, Field(ge=0, le=240)] = 0
    min_notice: Annotated[int, Field(ge=0, le=60 * 24 * 60)] = 240
    max_days_ahead: Annotated[int, Field(ge=1, le=730)] = 60
    slot_interval: Annotated[int, Field(ge=5, le=720)] | None = None
    daily_cap: Annotated[int, Field(ge=1, le=100)] | None = None
    schedule_id: str | None = None
    requires_approval: bool = False
    questions: Annotated[list[Question], Field(max_length=20)] = []
    instructions: Annotated[str, Field(max_length=2000)] = ""
    form_link: Annotated[str, Field(max_length=500)] = ""
    newsletter: bool = False
    reminders: Annotated[list[Annotated[int, Field(ge=5, le=60 * 24 * 14)]], Field(max_length=3)] = [1440]
    allow_cancel: bool = True
    allow_reschedule: bool = True
    change_notice: Annotated[int, Field(ge=0, le=60 * 24 * 30)] = 1440
    active: bool = True
    hidden: bool = False
    kind: Literal["appointment", "group"] = "appointment"
    """A one-to-one appointment, or a group: many people book places in the same session."""
    capacity: Annotated[int, Field(ge=1, le=1000)] = 10
    """Groups: places in each session, unless a session or its room says fewer."""
    waitlist: bool = True
    """Groups: people can wait for a place when a session is full."""
    needs_credit: bool = False
    """Groups, behind StudioHub with Members: a place needs a pack or membership, and holds
    `credit_cost` of the person's `credit_kind` credits."""
    credit_kind: Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,29}$")] = "class"
    credit_cost: Annotated[int, Field(ge=1, le=20)] = 1

    @field_validator("form_link")
    @classmethod
    def _link(cls, value: str) -> str:
        value = value.strip()
        if value and not value.startswith(("https://", "http://")):
            raise ValueError("The form link must start with https://")
        return value

    @model_validator(mode="after")
    def _location(self) -> TypeIn:
        if self.location_kind == "url" and not self.location_value.startswith(("https://", "http://")):
            raise ValueError("Give the meeting's web address, starting https://")
        if self.location_kind == "in_person" and not self.location_value.strip():
            raise ValueError("Give the address for in-person appointments")
        if self.location_kind == "phone" and self.phone_direction == "they_call" and not self.location_value.strip():
            raise ValueError("Give the number customers should call")
        if self.kind == "group":
            # Everyone in a session comes at the same time, for the same length, and needs no approval.
            self.durations, self.requires_approval, self.allow_reschedule = [], False, False
            if self.location_kind == "ask":
                raise ValueError("A group meets in one place: give the address, phone number or meeting link")
        else:
            self.needs_credit = False
        ids = [q.id for q in self.questions]
        if len(ids) != len(set(ids)):
            raise ValueError("Each question needs its own id")
        return self


COLUMNS = [
    "name",
    "slug",
    "description",
    "colour",
    "duration",
    "durations",
    "location_kind",
    "location_value",
    "phone_direction",
    "buffer_before",
    "buffer_after",
    "min_notice",
    "max_days_ahead",
    "slot_interval",
    "daily_cap",
    "schedule_id",
    "requires_approval",
    "questions",
    "instructions",
    "form_link",
    "newsletter",
    "reminders",
    "allow_cancel",
    "allow_reschedule",
    "change_notice",
    "active",
    "hidden",
    "kind",
    "capacity",
    "waitlist",
    "needs_credit",
    "credit_kind",
    "credit_cost",
]
JSON_COLUMNS = {"durations", "questions", "reminders"}
BOOL_COLUMNS = {
    "requires_approval", "newsletter", "allow_cancel", "allow_reschedule", "active", "hidden", "waitlist",
    "needs_credit",
}  # fmt: skip


def serialise(row: sqlite3.Row) -> dict[str, Any]:
    out: dict[str, Any] = {"id": row["id"], "user_id": row["user_id"], "position": row["position"]}
    for column in COLUMNS:
        value = row[column]
        if column in JSON_COLUMNS:
            value = json.loads(value)
        elif column in BOOL_COLUMNS:
            value = bool(value)
        out[column] = value
    out["created_at"], out["updated_at"] = row["created_at"], row["updated_at"]
    return out


def get_type(conn: sqlite3.Connection, type_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM booking_types WHERE id = ?", (type_id,)).fetchone()
    if row is None:
        raise not_found("Booking type", type_id)
    found: sqlite3.Row = row
    return found


def _may_edit(person: Person, row: sqlite3.Row) -> None:
    if row["user_id"] != person.id and not person.is_owner:
        raise ProblemError(403, "owner-only", "Only the owner can change someone else's booking types", None)


def _values(conn: sqlite3.Connection, body: TypeIn, user_id: str, type_id: str | None) -> dict[str, Any]:
    values = body.model_dump()
    slug = people.slugify(values["slug"] or values["name"]) or "appointment"
    clash = conn.execute(
        "SELECT 1 FROM booking_types WHERE user_id = ? AND slug = ? AND id != ?", (user_id, slug, type_id or "")
    ).fetchone()
    if clash:
        if values["slug"]:
            raise ProblemError(409, "slug-taken", "You already have a booking type at that address", None)
        slug = people.free_slug(conn, slug, "booking_types", " AND user_id = ?", (user_id,))
    values["slug"] = slug
    values["durations"] = sorted({d for d in values["durations"] if d != values["duration"]})
    values["reminders"] = sorted(set(values["reminders"]), reverse=True)
    if values["schedule_id"]:
        found = conn.execute(
            "SELECT 1 FROM schedules WHERE id = ? AND user_id = ?", (values["schedule_id"], user_id)
        ).fetchone()
        if not found:
            raise ProblemError(422, "unknown-schedule", "That schedule isn't one of theirs", None)
    for column in JSON_COLUMNS:
        values[column] = json.dumps(values[column])
    for column in BOOL_COLUMNS:
        values[column] = int(values[column])
    return values


@router.get("", summary="Booking types")
def list_types(conn: Db, person: UserPrincipal, user_id: str | None = None, everyone: bool = False) -> dict[str, Any]:
    """Your own, someone's (`user_id`), or the whole team's (`everyone=true`)."""
    sql = "SELECT t.*, u.name AS user_name, u.slug AS user_slug FROM booking_types t JOIN users u ON u.id = t.user_id"
    args: tuple[Any, ...] = ()
    if not everyone:
        sql += " WHERE t.user_id = ?"
        args = (user_id or person.id,)
    sql += " ORDER BY u.name COLLATE NOCASE, t.position, t.created_at"
    return {
        "data": [
            {**serialise(r), "user_name": r["user_name"], "user_slug": r["user_slug"]} for r in conn.execute(sql, args)
        ]
    }


@router.post("", status_code=201, summary="Add a booking type")
def add_type(body: TypeIn, conn: Db, person: UserPrincipal, user_id: str | None = None) -> dict[str, Any]:
    user = whose(conn, person, user_id)
    type_id = new_id("type")
    with transaction(conn):
        values = _values(conn, body, user["id"], None)
        position = conn.execute(
            "SELECT COALESCE(MAX(position), 0) + 1 FROM booking_types WHERE user_id = ?", (user["id"],)
        ).fetchone()[0]
        stamp = now()
        conn.execute(
            f"INSERT INTO booking_types (id, user_id, position, created_at, updated_at, {', '.join(COLUMNS)})"
            f" VALUES (?, ?, ?, ?, ?, {', '.join('?' for _ in COLUMNS)})",
            (type_id, user["id"], position, stamp, stamp, *(values[c] for c in COLUMNS)),
        )
        audit.record(conn, person.actor, "type.added", type_id, user=user["id"], name=body.name)
    return serialise(get_type(conn, type_id))


@router.get("/{type_id}", summary="A booking type")
def read_type(type_id: str, conn: Db, _: UserPrincipal) -> dict[str, Any]:
    return serialise(get_type(conn, type_id))


@router.put("/{type_id}", summary="Change a booking type")
def put_type(type_id: str, body: TypeIn, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    """Existing bookings keep the time, place and length they were booked with."""
    row = get_type(conn, type_id)
    _may_edit(person, row)
    with transaction(conn):
        if body.kind != row["kind"]:
            soon = utc_text(datetime.now(UTC))
            busy = (
                conn.execute(
                    "SELECT 1 FROM bookings WHERE type_id = ? AND session_id IS NULL"
                    " AND status IN ('pending', 'confirmed') AND end_utc > ? LIMIT 1",
                    (type_id, soon),
                ).fetchone()
                if body.kind == "group"
                else conn.execute(
                    "SELECT 1 FROM group_sessions WHERE type_id = ? AND status = 'scheduled' AND end_utc > ? LIMIT 1",
                    (type_id, soon),
                ).fetchone()
            )
            if busy:
                what = "appointments" if body.kind == "group" else "sessions"
                hint = "Make a new booking type instead, or a copy of this one."
                raise ProblemError(409, "kind-in-use", f"It has upcoming {what}", hint)
        values = _values(conn, body, row["user_id"], type_id)
        conn.execute(
            f"UPDATE booking_types SET {', '.join(f'{c} = ?' for c in COLUMNS)}, updated_at = ? WHERE id = ?",
            (*(values[c] for c in COLUMNS), now(), type_id),
        )
        audit.record(conn, person.actor, "type.changed", type_id, name=body.name)
    return serialise(get_type(conn, type_id))


@router.post("/{type_id}/duplicate", status_code=201, summary="Copy a booking type")
def duplicate_type(type_id: str, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    row = get_type(conn, type_id)
    _may_edit(person, row)
    copy = serialise(row)
    fields = {c: copy[c] for c in COLUMNS if c != "slug"} | {"name": f"{copy['name']} (copy)", "active": False}
    body = TypeIn.model_validate(fields)
    return add_type(body, conn, person, row["user_id"])


class Order(Strict):
    ids: Annotated[list[str], Field(max_length=200)]


@router.put("/order/{user_id}", summary="Put someone's booking types in order")
def order_types(user_id: str, body: Order, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    user = whose(conn, person, user_id)
    with transaction(conn):
        for position, type_id in enumerate(body.ids, start=1):
            conn.execute(
                "UPDATE booking_types SET position = ? WHERE id = ? AND user_id = ?", (position, type_id, user["id"])
            )
    return list_types(conn, person, user["id"])


@router.delete("/{type_id}", status_code=204, summary="Remove a booking type")
def delete_type(type_id: str, conn: Db, person: UserPrincipal) -> Response:
    """Bookings already made with it stay, with its name."""
    row = get_type(conn, type_id)
    _may_edit(person, row)
    with transaction(conn):
        conn.execute("DELETE FROM booking_types WHERE id = ?", (type_id,))
        audit.record(conn, person.actor, "type.removed", type_id, name=row["name"])
    return Response(status_code=204)
