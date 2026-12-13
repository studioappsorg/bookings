"""The Demo module's sample business (StudioHub README "Demo accounts"; the format is
studioappsorg/demo docs/formats/bookings.md, format 1).

StudioHub calls `GET /_studio/accounts/{a}/demo` (is the account empty?) and
`POST /_studio/accounts/{a}/demo/load`. Loading writes straight to the account's database in one
transaction, with the dates it's given: team members, rooms, classes and the timetable, the
sessions already held and booked (each tied to its timetable date, so the worker won't make it
again), the places in them and some one-to-one bookings. Nobody is emailed about any of it; the
usual reminders still go out, to the demo's mail sink, for places in the next day or so.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from . import people, store
from .bookings import manage_token
from .db import now, utc_text
from .ids import new_id

FORMAT = 1

DATA_TABLES = (
    # Children before parents. The organisation's settings, and people from the hub, stay.
    "waitlist", "bookings", "group_sessions", "timetable_skips", "timetable", "booking_types", "rooms", "customers",
    "outbox", "busy_times", "audit_log",
)  # fmt: skip


class DemoError(ValueError):
    """The document can't be loaded; the message says why."""


def is_empty(conn: sqlite3.Connection) -> bool:
    for table in ("booking_types", "bookings", "group_sessions", "customers"):
        if conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
            return False
    return True


def clear(conn: sqlite3.Connection) -> None:
    """Empty the account's records, for a reset. Call inside a transaction. Team members the demo
    made (no StudioHub link) go too; people from the hub stay."""
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for table in DATA_TABLES:
        if table in have:
            conn.execute(f"DELETE FROM {table}")
    demo_team = [
        r["id"] for r in conn.execute("SELECT id FROM users WHERE hub_user_id IS NULL AND password_hash = '!demo'")
    ]
    for user_id in demo_team:
        conn.execute(
            "DELETE FROM schedule_hours WHERE schedule_id IN (SELECT id FROM schedules WHERE user_id = ?)", (user_id,)
        )
        conn.execute("DELETE FROM schedules WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))


def load(conn: sqlite3.Connection, doc: dict[str, Any], hub_ids: dict[str, str]) -> dict[str, Any]:
    """Load the document. `hub_ids` maps team keys to StudioHub user IDs, for those who sign in.
    Call inside a transaction. Returns {ids, counts, warnings}."""
    if doc.get("format") != FORMAT:
        raise DemoError(f"Bookings loads format {FORMAT}, not {doc.get('format')}")
    records: dict[str, Any] = doc.get("records") or {}
    stamp = now()
    org = store.organisation(conn)
    tz = (doc.get("business") or {}).get("time_zone") or org["time_zone"]
    # What the business calls its staff, when the sample business says (Instructor, Stylist…).
    staff = (doc.get("business") or {}).get("staff") or {}
    if staff.get("one") and staff.get("many"):
        saved = store.get(conn, "organisation", {}) or {}
        store.put(
            conn, "organisation", {**saved, "staff_one": str(staff["one"])[:40], "staff_many": str(staff["many"])[:40]}
        )
    ids: dict[str, str] = {}
    warnings: list[str] = []
    counts: dict[str, int] = {}

    from .hub import upsert_user

    for member in records.get("team", []):
        email = member["email"].strip().lower()
        if member["key"] in hub_ids:
            user_id = upsert_user(conn, hub_ids[member["key"]], email, member["name"], "user")
        else:
            found = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
            if found is not None:
                user_id = str(found["id"])
            else:
                user_id = people.create_user(
                    conn, email=email, name=member["name"], password=None, role="user", time_zone=tz,
                    signs_in_with="studio",
                )  # fmt: skip
                # Marked as the demo's own, so a reset knows it may remove them; nobody signs in as them.
                conn.execute("UPDATE users SET password_hash = '!demo' WHERE id = ?", (user_id,))
        ids[member["key"]] = user_id
        # Instructors have a calendar link, and say whether they get the weekly email.
        conn.execute(
            "UPDATE users SET feed_token = COALESCE(feed_token, ?), weekly_email = ? WHERE id = ?",
            (manage_token(), int(bool(member.get("weekly_email"))), user_id),
        )
    counts["team"] = len(records.get("team", []))

    for n, r in enumerate(records.get("rooms", [])):
        room_id = new_id("room")
        conn.execute(
            "INSERT INTO rooms (id, name, capacity, position, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (room_id, r["name"], int(r["capacity"]), n, stamp, stamp),
        )
        ids[r["key"]] = room_id
    counts["rooms"] = len(records.get("rooms", []))

    kinds: dict[str, dict[str, Any]] = {}
    for n, t in enumerate(records.get("types", [])):
        type_id = new_id("type")
        location = t.get("location") or ""
        conn.execute(
            "INSERT INTO booking_types (id, user_id, slug, name, description, colour, duration, location_kind,"
            " location_value, kind, capacity, max_days_ahead, min_notice, hidden, position, needs_credit,"
            " credit_cost, waitlist, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'in_person', ?, ?, ?, 28, 60, ?, ?, ?, ?, ?, ?, ?)",
            (type_id, ids[t["owner"]], t["slug"], t["name"], t.get("description", ""), t.get("colour", "#2f7a68"),
             int(t["duration"]), location, t.get("kind", "group"), int(t.get("capacity", 10)),
             int(t["slug"].startswith("workplace")), n, int(bool(t.get("needs_credit"))), int(t.get("credit_cost", 1)),
             int(t.get("waitlist", True)), stamp, stamp),
        )  # fmt: skip
        ids[t["key"]] = type_id
        kinds[t["key"]] = {"name": t["name"], "location": location}
    counts["types"] = len(records.get("types", []))

    for row in records.get("timetable", []):
        timetable_id = new_id("timetable")
        hour, minute = (int(x) for x in row["start"].split(":"))
        conn.execute(
            "INSERT INTO timetable (id, type_id, user_id, room_id, weekday, start_min, starts_on, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (timetable_id, ids[row["type"]], ids[row["by"]], ids.get(row.get("room") or ""), int(row["weekday"]),
             hour * 60 + minute, row["starts_on"], stamp, stamp),
        )  # fmt: skip
        ids[row["key"]] = timetable_id
    counts["timetable"] = len(records.get("timetable", []))

    for c in records.get("customers", []):
        customer_id = new_id("customer")
        created = c.get("created_at") or stamp
        conn.execute(
            "INSERT INTO customers (id, email, name, phone, time_zone, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, '', ?, ?, ?)",
            (customer_id, c["email"].strip().lower(), c["name"], c.get("phone", ""), c.get("notes", ""), created,
             created),
        )  # fmt: skip
        ids[c["key"]] = customer_id
    counts["customers"] = len(records.get("customers", []))

    for s in records.get("sessions", []):
        session_id = new_id("session")
        kind = kinds[s["type"]]
        conn.execute(
            "INSERT INTO group_sessions (id, type_id, user_id, room_id, title, start_utc, end_utc, capacity, status,"
            " location_kind, location_value, note, created_by, timetable_id, occurs_on, changed, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'scheduled', 'in_person', ?, ?, 'demo', ?, ?, ?, ?, ?)",
            (session_id, ids[s["type"]], ids[s["by"]], ids.get(s.get("room") or ""), kind["name"], s["start"],
             s["end"], int(s["capacity"]), kind["location"], s.get("note", ""), ids.get(s.get("timetable") or ""),
             s.get("occurs_on"), int(bool(s.get("cover"))), stamp, stamp),
        )  # fmt: skip
        ids[s["key"]] = session_id
    counts["sessions"] = len(records.get("sessions", []))

    session_rows = {
        r["id"]: r for r in conn.execute("SELECT id, type_id, user_id, title, start_utc, end_utc FROM group_sessions")
    }
    for p in records.get("places", []):
        session = session_rows.get(ids.get(p["session"], ""))
        guest = ids.get(p["customer"])
        if session is None or guest is None:
            warnings.append(f"Skipped place {p['key']}: no session or customer")
            continue
        booking_id = new_id("booking")
        status = p.get("status", "confirmed")
        booked = p.get("booked_at") or stamp
        credit = p.get("credit", "") if p.get("credit", "") in ("held", "used", "returned", "waived") else ""
        conn.execute(
            "INSERT INTO bookings (id, type_id, user_id, customer_id, title, start_utc, end_utc, status, location_kind,"
            " customer_tz, manage_token, created_by, cancel_reason, cancelled_by, session_id, credit, credit_ref,"
            " credit_count, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'in_person', ?, ?, 'customer', ?, ?, ?, ?, ?, ?, ?, ?)",
            (booking_id, session["type_id"], session["user_id"], guest, session["title"], session["start_utc"],
             session["end_utc"], status, tz, manage_token(), p.get("reason", "") if status == "cancelled" else "",
             "customer" if status == "cancelled" else None, session["id"], credit,
             p.get("credit_ref", "") if credit else "", 1 if credit in ("held", "used", "returned") else 0, booked,
             p.get("cancelled_at") or booked),
        )  # fmt: skip
        ids[p["key"]] = booking_id
    counts["places"] = len(records.get("places", []))

    # Waiting lists: in line, or offered a place that came free (until a few hours from now).
    for w in records.get("waitlist", []):
        session = session_rows.get(ids.get(w["session"], ""))
        guest = ids.get(w["customer"])
        if session is None or guest is None:
            warnings.append(f"Skipped waiting list place {w['key']}: no session or customer")
            continue
        offered = w.get("status") == "offered"
        until = None
        if offered:
            start = datetime.fromisoformat(session["start_utc"].replace("Z", "+00:00"))
            until = min(datetime.now(UTC) + timedelta(hours=2), start - timedelta(minutes=20))
        joined = w.get("joined_at") or stamp
        conn.execute(
            "INSERT INTO waitlist (id, session_id, customer_id, customer_tz, status, via, token, offered_at,"
            " offer_until, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (new_id("waitlist"), session["id"], guest, tz, "offered" if offered else "waiting", w.get("via", "member"),
             manage_token(), stamp if offered else None, utc_text(until) if until else None, joined, joined),
        )  # fmt: skip
    counts["waitlist"] = len(records.get("waitlist", []))

    for a in records.get("appointments", []):
        client = ids.get(a["customer"])
        if client is None:
            warnings.append(f"Skipped appointment {a['key']}: no customer")
            continue
        booking_id = new_id("booking")
        booked = a.get("booked_at") or stamp
        conn.execute(
            "INSERT INTO bookings (id, type_id, user_id, customer_id, title, start_utc, end_utc, status, location_kind,"
            " customer_tz, manage_token, created_by, answers, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'in_person', ?, ?, 'customer', ?, ?, ?)",
            (booking_id, ids[a["type"]], ids[a["by"]], client, kinds[a["type"]]["name"], a["start"], a["end"],
             a.get("status", "confirmed"), tz, manage_token(), json.dumps([]), booked, booked),
        )  # fmt: skip
        ids[a["key"]] = booking_id
    counts["appointments"] = len(records.get("appointments", []))
    return {"ids": ids, "counts": counts, "warnings": warnings[:50]}
