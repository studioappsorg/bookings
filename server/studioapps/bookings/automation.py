"""
Bookings ·
server/studioapps/bookings/automation.py

What StudioHub's automations can ask Bookings to do (contract 2, design §6).

Both go through the same code as the team's "Book for a customer" and "Cancel" (bookings.py),
so the usual rules hold: a time can never be booked twice, and the customer gets their
confirmation or cancellation email unless `notify` is false. The audit log names the
automation. Called once per Idempotency-Key, kept with the booking itself (hubactions.py).

- `booking.create`: book a customer into a booking type at a time (with its time zone).
  Outside the published times only with `force`; never on top of another booking (`422`).
- `booking.cancel`: cancel an upcoming booking.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import datetime
from typing import Any

from . import bookings
from .errors import ProblemError
from .hubactions import AUTOMATION, Keep, missing

OWNERS = ["owner"]

MANIFEST_ACTIONS: list[dict[str, Any]] = [
    {
        "id": "booking.create",
        "name": "Book an appointment",
        "input": {
            "type": "object",
            "required": ["type_id", "start", "customer"],
            "additionalProperties": False,
            "properties": {
                "type_id": {"type": "string", "minLength": 1, "maxLength": 40},
                "start": {"type": "string", "description": "ISO date and time with its zone", "maxLength": 40},
                "duration": {"type": "integer", "minimum": 5, "maximum": 1440},
                "customer": {
                    "type": "object",
                    "required": ["name", "email"],
                    "properties": {
                        "name": {"type": "string", "minLength": 1, "maxLength": 200},
                        "email": {"type": "string", "format": "email", "maxLength": 320},
                        "phone": {"type": "string", "maxLength": 40},
                        "time_zone": {"type": "string", "maxLength": 64},
                    },
                },
                "answers": {"type": "object"},
                "location": {"type": "string", "maxLength": 500},
                "notes": {"type": "string", "maxLength": 5000},
                "force": {"type": "boolean"},
                "notify": {"type": "boolean"},
            },
        },
        "returns": ["booking_id", "status", "title", "start", "end", "customer_id", "with"],
        "roles": OWNERS,
    },
    {
        "id": "booking.cancel",
        "name": "Cancel a booking",
        "input": {
            "type": "object",
            "required": ["booking_id"],
            "additionalProperties": False,
            "properties": {
                "booking_id": {"type": "string", "minLength": 1, "maxLength": 40},
                "reason": {"type": "string", "maxLength": 500},
                "notify": {"type": "boolean"},
            },
        },
        "returns": ["booking_id", "status"],
        "roles": OWNERS,
    },
    # StudioHub's "Bring in existing contacts" (F10): the team's customers, in the shared shape.
    {
        "id": "people.list",
        "name": "List people",
        "input": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "after": {"type": "string", "maxLength": 320},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            },
        },
        "returns": ["people", "next"],
    },
    {
        "id": "people.link",
        "name": "Keep people's Contact ids",
        "input": {
            "type": "object",
            "required": ["links"],
            "additionalProperties": False,
            "properties": {
                "links": {
                    "type": "array",
                    "maxItems": 500,
                    "items": {
                        "type": "object",
                        "required": ["email", "contact_id"],
                        "properties": {
                            "email": {"type": "string", "maxLength": 320},
                            "contact_id": {"type": "string", "maxLength": 40},
                        },
                    },
                }
            },
        },
        "returns": ["linked"],
    },
]

BOOKING_EXAMPLE: dict[str, Any] = {
    "id": "bkg_01JEXAMPLE0000000000000000",
    "status": "confirmed",
    "title": "Massage, 60 minutes",
    "type_id": "typ_01JEXAMPLE0000000000000000",
    "type_slug": "massage",
    "start": "2026-12-10T01:00:00Z",
    "end": "2026-12-10T02:00:00Z",
    "when": "Thu 10 Dec, 9:00 AM",
    "location_kind": "in_person",
    "location": "12 Hay St, Perth",
    "with": {"id": "usr_01JEXAMPLE0000000000000000", "name": "Ada Lovelace", "email": "ada@example.com"},
    "customer": {
        "id": "cus_01JEXAMPLE0000000000000000",
        "name": "Sam Lee",
        "email": "sam@example.com",
        "phone": "",
        "time_zone": "Australia/Perth",
    },
    "answers": [],
    "newsletter": False,
    "cancel_reason": "",
    "created_at": "2026-12-06T03:00:00Z",
    "updated_at": "2026-12-06T03:00:00Z",
}


def actor() -> str:
    """How the audit log names an automation."""
    return f"automation:{AUTOMATION.get() or 'unnamed'}"[:120]


def _short(conn: sqlite3.Connection, booking_id: str) -> dict[str, Any]:
    row = bookings.detail(conn, booking_id)
    return {
        "booking_id": booking_id,
        "status": row["status"],
        "title": row["title"],
        "start": row["start_utc"],
        "end": row["end_utc"],
        "customer_id": row["customer_id"],
        "with": {"id": row["user_id"], "name": row.get("user_name", "")},
    }


def booking_create(conn: sqlite3.Connection, given: dict[str, Any], keep: Keep) -> dict[str, Any]:
    customer = given.get("customer") if isinstance(given.get("customer"), dict) else None
    if not customer or not str(customer.get("name", "")).strip() or "@" not in str(customer.get("email", "")):
        raise ProblemError(422, "bad-customer", "The customer needs a name and an email address")
    try:
        start = datetime.fromisoformat(str(given.get("start", "")).replace("Z", "+00:00"))
    except ValueError:
        raise ProblemError(422, "bad-start", "The start isn't a date and time", None) from None
    if start.tzinfo is None:
        raise ProblemError(422, "bad-start", "The start time needs its time zone", None)
    if conn.execute("SELECT 1 FROM booking_types WHERE id = ?", (given.get("type_id"),)).fetchone() is None:
        raise missing("booking type", str(given.get("type_id")))
    zone = str(customer.get("time_zone") or "")[:64]
    raw_answers = given.get("answers")
    answers: dict[str, Any] = raw_answers if isinstance(raw_answers, dict) else {}
    reply: dict[str, Any] = {}

    def remember(inside: sqlite3.Connection, booking_id: str) -> None:
        reply.update(_short(inside, booking_id))
        keep(inside, reply)

    try:
        bookings.create(
            conn,
            bookings.NewBooking(
                type_id=str(given["type_id"]),
                start=start,
                duration=int(given["duration"]) if given.get("duration") else None,
                customer=bookings.CustomerIn(
                    str(customer["name"])[:200],
                    str(customer["email"])[:320],
                    str(customer.get("phone", ""))[:40],
                    zone,
                ),
                answers=answers,
                customer_tz=zone or "UTC",
                actor=actor(),
                check_free=not given.get("force"),
                staff_notes=str(given.get("notes", ""))[:5000],
                notify_customer=given.get("notify", True) is not False,
                location_value=str(given.get("location", "")) or None,
            ),
            also=remember,
        )
    except ProblemError as exc:
        if exc.status == 409:  # the time's taken: waiting won't change that
            raise ProblemError(422, exc.slug, exc.title, exc.detail) from None
        raise
    return reply


def booking_cancel(conn: sqlite3.Connection, given: dict[str, Any], keep: Keep) -> dict[str, Any]:
    booking_id = str(given.get("booking_id", ""))
    if conn.execute("SELECT 1 FROM bookings WHERE id = ?", (booking_id,)).fetchone() is None:
        raise missing("booking", booking_id)
    reply: dict[str, Any] = {}

    def remember(inside: sqlite3.Connection, done: str) -> None:
        reply.update({"booking_id": done, "status": "cancelled"})
        keep(inside, reply)

    try:
        bookings.cancel(
            conn, booking_id, actor=actor(), reason=str(given.get("reason", ""))[:500],
            notify_customer=given.get("notify", True) is not False, also=remember,
        )  # fmt: skip
    except ProblemError as exc:
        if exc.status == 409:  # already cancelled or over
            raise ProblemError(422, exc.slug, exc.title, exc.detail) from None
        raise
    return reply


def people_list(conn: sqlite3.Connection, given: dict[str, Any], keep: Keep) -> dict[str, Any]:
    """A page of the team's customers, by email (StudioHub design §4.4)."""
    after = str(given.get("after") or "")[:320].lower()
    limit = max(1, min(int(given.get("limit") or 200), 500))
    rows = conn.execute(
        "SELECT email, name, phone, hub_contact_id FROM customers WHERE email > ? ORDER BY email LIMIT ?",
        (after, limit + 1),
    ).fetchall()
    people = [
        {"email": r["email"]}
        | ({"name": r["name"]} if r["name"] else {})
        | ({"phone": r["phone"]} if r["phone"] else {})
        | ({"contact_id": r["hub_contact_id"]} if r["hub_contact_id"] else {})
        for r in rows[:limit]
    ]
    return {"people": people, "next": rows[limit - 1]["email"] if len(rows) > limit else None}


def people_link(conn: sqlite3.Connection, given: dict[str, Any], keep: Keep) -> dict[str, Any]:
    linked = 0
    for link in given.get("links") or []:
        email = str(link.get("email") or "").strip().lower()
        contact_id = str(link.get("contact_id") or "")[:40]
        if email and contact_id:
            linked += conn.execute(
                "UPDATE customers SET hub_contact_id = ? WHERE email = ?", (contact_id, email)
            ).rowcount
    return {"linked": linked}


ACTIONS: dict[str, Callable[[sqlite3.Connection, dict[str, Any], Keep], dict[str, Any]]] = {
    "people.list": people_list,
    "people.link": people_link,
    "booking.create": booking_create,
    "booking.cancel": booking_cancel,
}
