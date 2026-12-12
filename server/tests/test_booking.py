"""
Bookings ·
server/tests/test_booking.py

Tests (0.3–0.5): hours, overrides and blocked time; booking types; the public booking pages;
booking, with the time checked again on submit; and that a time can never be booked twice,
even by many customers at once.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from studioapps.bookings import bookings
from studioapps.bookings.config import Settings
from studioapps.bookings.db import connect
from studioapps.bookings.errors import ProblemError

PERTH = ZoneInfo("Australia/Perth")


def next_monday() -> date:
    today = datetime.now(PERTH).date()
    return today + timedelta(days=7 - today.weekday() + 7)  # Monday after next: always in range


def at(day: date, hour: int, minute: int = 0, zone: ZoneInfo = PERTH) -> str:
    return datetime.combine(day, datetime.min.time(), zone).replace(hour=hour, minute=minute).isoformat()


CONSULT = {
    "name": "Consultation",
    "duration": 60,
    "location_kind": "in_person",
    "location_value": "12 Hay St, Perth",
    "min_notice": 0,
    "questions": [
        {"id": "topic", "label": "What would you like to talk about?", "kind": "long_text", "required": True},
        {"id": "first", "label": "First visit?", "kind": "choice", "options": ["Yes", "No"]},
    ],
}


def add_type(client: TestClient, headers: dict[str, str], **changes: Any) -> dict[str, Any]:
    response = client.post("/api/v1/types", json={**CONSULT, **changes}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def book(client: TestClient, start: str, email: str = "cara@example.com", **changes: Any) -> Any:
    body = {
        "start": start,
        "name": "Cara Customer",
        "email": email,
        "time_zone": "Europe/London",
        "answers": {"topic": "My chart", "first": "Yes"},
        **changes,
    }
    return client.post("/api/v1/public/users/olive-owner/types/consultation/book", json=body)


# ---------------------------------------------------------------------------
# Hours, overrides and blocks


def test_new_people_start_with_weekday_hours(client: TestClient, owner: dict[str, str]) -> None:
    found = client.get("/api/v1/availability").json()
    [schedule] = found["schedules"]
    assert schedule["is_default"] and len(schedule["hours"]) == 5
    assert schedule["hours"][0] == {"weekday": 1, "start": 540, "end": 1020}


def test_schedules_reject_overlaps_and_keep_a_default(client: TestClient, owner: dict[str, str]) -> None:
    [schedule] = client.get("/api/v1/availability").json()["schedules"]
    bad = client.put(
        f"/api/v1/availability/schedules/{schedule['id']}",
        json={"name": "X", "is_default": True, "hours": [
            {"weekday": 1, "start": 540, "end": 720}, {"weekday": 1, "start": 700, "end": 800},
        ]},
        headers=owner,
    )  # fmt: skip
    assert bad.json()["type"].endswith("overlapping-hours")
    split = client.put(
        f"/api/v1/availability/schedules/{schedule['id']}",
        json={"name": "Split days", "is_default": True, "hours": [
            {"weekday": 2, "start": 480, "end": 720}, {"weekday": 2, "start": 780, "end": 1080},
        ]},
        headers=owner,
    )  # fmt: skip
    assert split.status_code == 200 and len(split.json()["hours"]) == 2
    assert client.delete(f"/api/v1/availability/schedules/{schedule['id']}", headers=owner).status_code == 409


def test_overrides_and_blocks_change_free_times(client: TestClient, owner: dict[str, str]) -> None:
    kind = add_type(client, owner)
    monday = next_monday()
    url = f"/api/v1/public/users/olive-owner/types/consultation/slots?start={monday}&end={monday}&tz=Australia/Perth"
    assert len(client.get(url).json()["days"][monday.isoformat()]) == 8

    client.put(
        f"/api/v1/availability/overrides/{monday}",
        json={"day": monday.isoformat(), "periods": [[600, 720]]},
        headers=owner,
    )
    assert len(client.get(url).json()["days"][monday.isoformat()]) == 2
    client.put(
        f"/api/v1/availability/overrides/{monday}", json={"day": monday.isoformat(), "periods": []}, headers=owner
    )
    assert client.get(url).json()["days"] == {}
    client.delete(f"/api/v1/availability/overrides/{monday}", headers=owner)

    blocked = client.post(
        "/api/v1/availability/blocks",
        json={"start_date": monday.isoformat(), "start_time": "12:00", "end_time": "14:00", "reason": "Dentist"},
        headers=owner,
    )
    assert blocked.status_code == 201
    times = client.get(url).json()["days"][monday.isoformat()]
    assert len(times) == 6
    leave = client.post(
        "/api/v1/availability/blocks",
        json={"kind": "leave", "all_day": True, "start_date": monday.isoformat()},
        headers=owner,
    ).json()
    assert leave["end_date"] == monday.isoformat()
    assert client.get(url).json()["days"] == {}
    assert kind["slug"] == "consultation"


def test_staff_cant_change_other_peoples_hours(client: TestClient, owner: dict[str, str]) -> None:
    from .conftest import PASSWORD, log_in

    client.post("/api/v1/users", json={"name": "Sam", "email": "sam@example.com", "password": PASSWORD}, headers=owner)
    owner_id = client.get("/api/v1/auth/me").json()["user"]["id"]
    staff = log_in(client, "sam@example.com")
    # With the team calendar on (the default) they can look, but not change.
    assert client.get(f"/api/v1/availability?user_id={owner_id}").status_code == 200
    block = {"kind": "leave", "all_day": True, "start_date": "2030-01-07"}
    assert client.post(f"/api/v1/availability/blocks?user_id={owner_id}", json=block, headers=staff).status_code == 403
    assert client.post(
        f"/api/v1/types?user_id={owner_id}", json=CONSULT, headers=staff
    ).status_code == 403  # fmt: skip


# ---------------------------------------------------------------------------
# Booking types


def test_type_validation(client: TestClient, owner: dict[str, str]) -> None:
    no_address = client.post("/api/v1/types", json={**CONSULT, "location_value": ""}, headers=owner)
    assert no_address.status_code == 422
    one_choice = client.post(
        "/api/v1/types",
        json={**CONSULT, "questions": [{"id": "x", "label": "Pick", "kind": "choice", "options": ["Only"]}]},
        headers=owner,
    )
    assert one_choice.status_code == 422
    first = add_type(client, owner)
    second = add_type(client, owner)
    assert first["slug"] == "consultation" and second["slug"] == "consultation-2"
    copy = client.post(f"/api/v1/types/{first['id']}/duplicate", headers=owner).json()
    assert copy["name"] == "Consultation (copy)" and copy["active"] is False


# ---------------------------------------------------------------------------
# Public pages and booking


def test_public_pages_show_only_whats_needed(client: TestClient, owner: dict[str, str]) -> None:
    add_type(client, owner)
    add_type(client, owner, name="Secret", hidden=True)
    page = client.get("/api/v1/public/users/olive-owner").json()
    assert [t["name"] for t in page["types"]] == ["Consultation"]
    assert "email" not in page["user"] and page["organisation"]["name"] == "Example Studio"
    assert client.get("/api/v1/public/users/olive-owner/types/secret").status_code == 200  # by its link
    org = client.get("/api/v1/public/page").json()
    assert [p["slug"] for p in org["people"]] == ["olive-owner"]
    assert client.get("/api/v1/public/users/nobody").status_code == 404


def test_book_then_the_time_is_gone(client: TestClient, owner: dict[str, str]) -> None:
    add_type(client, owner)
    monday = next_monday()
    made = book(client, at(monday, 10))
    assert made.status_code == 201, made.text
    booking = made.json()
    assert booking["status"] == "confirmed" and booking["location"] == "12 Hay St, Perth"
    assert booking["time_zone"] == "Europe/London"

    again = book(client, at(monday, 10), email="dan@example.com")
    assert again.status_code == 409 and again.json()["type"].endswith("slot-taken")
    off_grid = book(client, at(monday, 10, 30), email="dan@example.com")
    assert off_grid.status_code == 409
    weekend = book(client, at(monday + timedelta(days=5), 10), email="dan@example.com")
    assert weekend.status_code == 409

    # Customers see free times in their own zone, grouped by their own dates.
    london = client.get(
        f"/api/v1/public/users/olive-owner/types/consultation/slots?start={monday - timedelta(days=1)}&end={monday}"
        "&tz=Europe/London"
    ).json()["days"]
    flat = [s for times in london.values() for s in times]
    assert datetime.fromisoformat(at(monday, 10)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") not in flat
    assert len(flat) == 7


def test_answers_are_checked(client: TestClient, owner: dict[str, str]) -> None:
    add_type(client, owner)
    missing = book(client, at(next_monday(), 11), answers={"first": "Yes"})
    assert missing.status_code == 422 and "talk about" in missing.json()["title"]
    wrong = book(client, at(next_monday(), 11), answers={"topic": "x", "first": "Maybe"})
    assert wrong.status_code == 422


def test_honeypot_and_minimum_notice(client: TestClient, owner: dict[str, str]) -> None:
    add_type(client, owner, min_notice=60 * 24 * 30)
    assert book(client, at(next_monday(), 11), website="http://spam.example").status_code == 422
    assert book(client, at(next_monday(), 11)).status_code == 409  # inside the 30 days' notice


def test_customers_are_remembered_by_email(client: TestClient, owner: dict[str, str]) -> None:
    add_type(client, owner)
    monday = next_monday()
    book(client, at(monday, 9))
    book(client, at(monday, 11), email="CARA@example.com", name="Cara C.")
    found = client.get("/api/v1/customers?limit=10&offset=0").json()
    customers = found["data"]
    assert found["total"] == 1 and client.get("/api/v1/customers?q=nobody").json()["total"] == 0
    assert len(customers) == 1 and customers[0]["bookings"] == 2 and customers[0]["name"] == "Cara C."


def test_manage_link_reschedule_and_cancel(client: TestClient, owner: dict[str, str]) -> None:
    add_type(client, owner)
    monday = next_monday()
    token = book(client, at(monday, 10)).json()["token"]
    view = client.get(f"/api/v1/public/manage/{token}").json()
    assert view["cant_cancel"] is None and view["cant_reschedule"] is None
    moved = client.post(f"/api/v1/public/manage/{token}/reschedule", json={"start": at(monday, 14)})
    assert moved.status_code == 200 and moved.json()["start_utc"].startswith(
        datetime.fromisoformat(at(monday, 14)).astimezone(UTC).strftime("%Y-%m-%dT%H")
    )
    assert book(client, at(monday, 10), email="dan@example.com").status_code == 201  # the old time is free again
    cancelled = client.post(f"/api/v1/public/manage/{token}/cancel", json={"reason": "Sorry"})
    assert cancelled.json()["status"] == "cancelled"
    assert client.post(f"/api/v1/public/manage/{token}/cancel", json={}).status_code == 409
    assert client.get("/api/v1/public/manage/not-a-real-token").status_code == 404


def test_change_notice_and_switches(client: TestClient, owner: dict[str, str]) -> None:
    add_type(client, owner, allow_cancel=False, change_notice=60 * 24 * 29)
    token = book(client, at(next_monday(), 10)).json()["token"]
    view = client.get(f"/api/v1/public/manage/{token}").json()
    assert "isn't available" in view["cant_cancel"]
    assert "notice" in view["cant_reschedule"]


def test_approval(client: TestClient, owner: dict[str, str]) -> None:
    add_type(client, owner, requires_approval=True, location_kind="jitsi", location_value="")
    made = book(client, at(next_monday(), 10)).json()
    assert made["status"] == "pending" and made["location"] == ""  # the meeting link waits for approval
    [waiting] = client.get("/api/v1/bookings/pending").json()["data"]
    approved = client.post(f"/api/v1/bookings/{waiting['id']}/approve", headers=owner).json()
    assert approved["status"] == "confirmed" and approved["location_value"].startswith("https://meet.jit.si/")
    assert client.post(f"/api/v1/bookings/{waiting['id']}/approve", headers=owner).status_code == 409


def test_staff_booking_force_and_overlap(client: TestClient, owner: dict[str, str]) -> None:
    kind = add_type(client, owner)
    saturday = next_monday() + timedelta(days=5)
    customer = {"name": "Walk In", "email": "walkin@example.com"}
    closed = client.post(
        "/api/v1/bookings", json={"type_id": kind["id"], "start": at(saturday, 10), "customer": customer},
        headers=owner,
    )  # fmt: skip
    assert closed.status_code == 409
    forced = client.post(
        "/api/v1/bookings",
        json={"type_id": kind["id"], "start": at(saturday, 10), "customer": customer, "force": True,
              "answers": {"topic": "x"}},
        headers=owner,
    )  # fmt: skip
    assert forced.status_code == 201, forced.text
    assert forced.json()["customer_tz"] == "Australia/Perth"
    on_top = client.post(
        "/api/v1/bookings",
        json={"type_id": kind["id"], "start": at(saturday, 10, 30), "customer": customer, "force": True,
              "answers": {"topic": "x"}},
        headers=owner,
    )  # fmt: skip
    assert on_top.status_code == 409  # forcing never allows an overlap


def test_the_trigger_refuses_overlaps_even_without_the_checks(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    add_type(client, owner)
    monday = next_monday()
    book(client, at(monday, 10))
    conn = connect(settings.database_path("main"))
    row = dict(conn.execute("SELECT * FROM bookings").fetchone())
    row.update(id="bkg_copy", manage_token="another", start_utc=row["start_utc"].replace(":00:00Z", ":30:00Z"))
    columns = ", ".join(row)
    with pytest.raises(sqlite3.IntegrityError, match="overlaps"):
        conn.execute(f"INSERT INTO bookings ({columns}) VALUES ({', '.join('?' for _ in row)})", list(row.values()))
    conn.close()


def test_many_customers_one_time_exactly_one_booking(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    """Twenty customers press Book on the same time at once, each on their own connection."""
    kind = add_type(client, owner)
    start = datetime.fromisoformat(at(next_monday(), 15))
    results: list[str] = []
    barrier = threading.Barrier(20)

    def attempt(n: int) -> None:
        conn = connect(settings.database_path("main"))
        try:
            barrier.wait()
            bookings.create(
                conn,
                bookings.NewBooking(
                    type_id=kind["id"],
                    start=start,
                    customer=bookings.CustomerIn(f"Customer {n}", f"c{n}@example.com"),
                    answers={"topic": "x"},
                ),
            )
            results.append("booked")
        except ProblemError as problem:
            results.append(problem.slug)
        finally:
            conn.close()

    threads = [threading.Thread(target=attempt, args=(n,)) for n in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count("booked") == 1
    assert results.count("slot-taken") == 19
    conn = connect(settings.database_path("main"))
    assert conn.execute("SELECT COUNT(*) FROM bookings").fetchone()[0] == 1
    conn.close()


def test_team_members_see_only_their_own(client: TestClient, owner: dict[str, str]) -> None:
    """With the team calendar switched off."""
    from .conftest import PASSWORD, log_in

    add_type(client, owner)
    book(client, at(next_monday(), 10))
    client.post("/api/v1/users", json={"name": "Sam", "email": "sam@example.com", "password": PASSWORD}, headers=owner)
    org = client.get("/api/v1/organisation").json()
    client.put("/api/v1/organisation", json={**org, "team_calendar": "own"}, headers=owner).raise_for_status()
    log_in(client, "sam@example.com")
    assert client.get("/api/v1/bookings").json()["data"] == []
    assert client.get("/api/v1/customers").json()["data"] == []
