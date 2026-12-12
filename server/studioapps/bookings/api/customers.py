"""
Bookings ·
server/studioapps/bookings/api/customers.py

/api/v1/customers: everyone who has booked, made from their bookings (customers never sign in).

Team members see customers who have booked with them; the owner sees all. "Forget" removes a
customer's personal details from their bookings for good, for privacy requests.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import Field

from .. import audit, bookings, search
from ..db import now, transaction
from ..deps import Db, OwnerPrincipal, Person, UserPrincipal
from ..errors import not_found
from ..ids import new_id
from ..schemas import Strict

router = APIRouter(prefix="/customers", tags=["Customers"])

SUMMARY = (
    "SELECT c.*, COUNT(b.id) AS bookings, MAX(b.start_utc) AS last_booking"
    " FROM customers c LEFT JOIN bookings b ON b.customer_id = c.id"
)


def _row(row: sqlite3.Row) -> dict[str, Any]:
    keys = row.keys()
    out = {k: row[k] for k in ("id", "email", "name", "phone", "time_zone", "notes", "created_at", "updated_at")}
    for extra in ("bookings", "last_booking"):
        if extra in keys:
            out[extra] = row[extra]
    return out


def _visible(conn: sqlite3.Connection, person: Person, customer_id: str, *, change: bool = True) -> sqlite3.Row:
    """The owner and managers see and change every customer; the team see every customer when the
    team calendar is on, and change those who've booked them."""
    row = conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
    if row is None:
        raise not_found("Customer", customer_id)
    if not (person.manages or (not change and person.sees_team)):
        mine = conn.execute(
            "SELECT 1 FROM bookings WHERE customer_id = ? AND user_id = ? LIMIT 1", (customer_id, person.id)
        ).fetchone()
        if not mine:
            raise not_found("Customer", customer_id)
    found: sqlite3.Row = row
    return found


@router.get("", summary="Customers")
def list_customers(
    conn: Db,
    person: UserPrincipal,
    q: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    where, args = [], []
    if not person.sees_team:
        where.append("c.id IN (SELECT customer_id FROM bookings WHERE user_id = ?)")
        args.append(person.id)
    if q:
        where.append(search.CUSTOMER_MATCH)  # as StudioHub's search everywhere matches
        args.extend(search.pattern(q))
    matching = " WHERE " + " AND ".join(where) if where else ""
    total = conn.execute("SELECT COUNT(*) FROM customers c" + matching, args).fetchone()[0]
    sql = SUMMARY + matching
    sql += " GROUP BY c.id ORDER BY c.name COLLATE NOCASE LIMIT ? OFFSET ?"
    rows = conn.execute(sql, [*args, limit + 1, offset]).fetchall()
    return {"data": [_row(r) for r in rows[:limit]], "more": len(rows) > limit, "total": total}


@router.get("/{customer_id}", summary="A customer and their bookings")
def read_customer(customer_id: str, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    row = _visible(conn, person, customer_id, change=False)
    sql = bookings.LIST_SQL + " WHERE b.customer_id = ?"
    args: list[Any] = [customer_id]
    if not person.sees_team:
        sql += " AND b.user_id = ?"
        args.append(person.id)
    history = conn.execute(sql + " ORDER BY b.start_utc DESC", args).fetchall()
    return {**_row(row), "history": [bookings.serialise(b) for b in history]}


class CustomerUpdate(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    phone: Annotated[str, Field(max_length=40)] | None = None
    notes: Annotated[str, Field(max_length=5000)] | None = None


@router.patch("/{customer_id}", summary="Change a customer's details or the team's notes")
def update_customer(customer_id: str, body: CustomerUpdate, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    _visible(conn, person, customer_id)
    changes = body.model_dump(exclude_none=True)
    with transaction(conn):
        for key, value in changes.items():
            conn.execute(f"UPDATE customers SET {key} = ?, updated_at = ? WHERE id = ?", (value, now(), customer_id))
        audit.record(conn, person.actor, "customer.changed", customer_id, fields=sorted(changes))
    return read_customer(customer_id, conn, person)


@router.post("/{customer_id}/forget", summary="Remove a customer's personal details for good")
def forget(customer_id: str, conn: Db, person: OwnerPrincipal) -> dict[str, Any]:
    """Their bookings stay (as 'Removed customer'), without their name, email, phone, answers
    or notes. Upcoming bookings are cancelled first, without emailing them."""
    _visible(conn, person, customer_id)
    upcoming = conn.execute(
        "SELECT id FROM bookings WHERE customer_id = ? AND status IN ('pending', 'confirmed') AND start_utc > ?",
        (customer_id, now()),
    ).fetchall()
    for row in upcoming:
        bookings.cancel(conn, row["id"], actor=person.actor, reason="Customer details removed", notify_customer=False)
    with transaction(conn):
        placeholder = f"removed-{new_id('customer')[4:].lower()}@invalid"
        conn.execute(
            "UPDATE customers SET name = 'Removed customer', email = ?, phone = '', notes = '', time_zone = '',"
            " updated_at = ? WHERE id = ?",
            (placeholder, now(), customer_id),
        )
        conn.execute("UPDATE bookings SET answers = '[]', staff_notes = '' WHERE customer_id = ?", (customer_id,))
        audit.record(conn, person.actor, "customer.forgotten", customer_id)
    return {"forgotten": True, "cancelled": [r["id"] for r in upcoming]}
