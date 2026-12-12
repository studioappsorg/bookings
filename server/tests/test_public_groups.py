"""
Bookings ·
server/tests/test_public_groups.py

Tests (0.20, G3): customers see a group's sessions with places left and book a place without an
account; booking opens and closes with the group's window; full sessions refuse; the manage
link cancels a place but never moves it.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from .test_booking import at, next_monday
from .test_groups import add_group, add_session, place


def week_of(client: TestClient, **params: str) -> dict:
    monday = next_monday()
    return client.get(
        "/api/v1/public/classes", params={"start": monday.isoformat(), "days": 7, "tz": "Australia/Perth", **params}
    ).json()


def test_customers_see_sessions_and_book_a_place(client: TestClient, owner: dict[str, str]) -> None:
    group = add_group(client, owner, capacity=2, max_days_ahead=60, questions=[
        {"id": "injuries", "label": "Any injuries?", "kind": "text", "required": True},
    ])  # fmt: skip
    session = add_session(client, owner, group["id"], at(next_monday(), 6))
    client.cookies.clear()
    page = client.get("/api/v1/public/page").json()
    assert [g["slug"] for g in page["groups"]] == ["vinyasa"] and page["people"] == []
    found = week_of(client)
    day = next_monday().isoformat()
    assert [s["id"] for s in found["days"][day]] == [session["id"]]
    shown = found["days"][day][0]
    assert shown["places_left"] == 2 and shown["open"] and shown["with"] == "Olive Owner"
    detail = client.get(f"/api/v1/public/sessions/{session['id']}").json()
    assert detail["group"]["questions"][0]["id"] == "injuries"
    missing = client.post(
        f"/api/v1/public/sessions/{session['id']}/book", json={"name": "Cara", "email": "cara@example.com"}
    )
    assert missing.status_code == 422
    booked = client.post(
        f"/api/v1/public/sessions/{session['id']}/book",
        json={
            "name": "Cara",
            "email": "cara@example.com",
            "time_zone": "Australia/Perth",
            "answers": {"injuries": "none"},
        },
    )
    assert booked.status_code == 201, booked.text
    view = booked.json()
    assert view["group"] is True and view["cant_reschedule"] and view["cant_cancel"] is None
    assert view["location"] == "Main studio, 12 Hay St"
    assert week_of(client)["days"][day][0]["places_left"] == 1
    again = client.post(
        f"/api/v1/public/sessions/{session['id']}/book",
        json={"name": "Cara", "email": "cara@example.com", "answers": {"injuries": "none"}},
    )
    assert again.status_code == 409
    # The manage link cancels the place.
    cancelled = client.post(f"/api/v1/public/manage/{view['token']}/cancel", json={})
    assert cancelled.json()["status"] == "cancelled"
    moved = client.post(f"/api/v1/public/manage/{view['token']}/reschedule", json={"start": at(next_monday(), 8)})
    assert moved.status_code == 409


def test_full_sessions_say_so_and_refuse(client: TestClient, owner: dict[str, str]) -> None:
    group = add_group(client, owner, capacity=1, max_days_ahead=60)
    session = add_session(client, owner, group["id"], at(next_monday(), 6))
    place(client, owner, session["id"], 1)
    client.cookies.clear()
    shown = week_of(client)["days"][next_monday().isoformat()][0]
    assert shown["full"] and shown["places_left"] == 0
    full = client.post(
        f"/api/v1/public/sessions/{session['id']}/book", json={"name": "Cara", "email": "cara@example.com"}
    )
    assert full.status_code == 409 and full.json()["type"].endswith("session-full")


def test_booking_opens_and_closes_with_the_window(client: TestClient, owner: dict[str, str]) -> None:
    group = add_group(client, owner, max_days_ahead=3, min_notice=60)
    far = add_session(client, owner, group["id"], at(next_monday() + timedelta(days=14), 6))
    soon_start = datetime.now().astimezone() + timedelta(minutes=30)
    soon = add_session(client, owner, group["id"], soon_start.isoformat())
    client.cookies.clear()
    body = {"name": "Cara", "email": "cara@example.com"}
    assert client.post(f"/api/v1/public/sessions/{far['id']}/book", json=body).json()["type"].endswith("too-early")
    assert client.post(f"/api/v1/public/sessions/{soon['id']}/book", json=body).json()["type"].endswith("too-late")
    today = client.get(
        "/api/v1/public/classes",
        params={"start": soon_start.astimezone(UTC).date().isoformat(), "days": 2, "tz": "UTC"},
    ).json()
    listed = [s for d in today["days"].values() for s in d]
    assert [s["id"] for s in listed] == [soon["id"]] and listed[0]["open"] is False


def test_hidden_and_switched_off_groups_stay_off_the_page(client: TestClient, owner: dict[str, str]) -> None:
    hidden = add_group(client, owner, name="Teacher training", hidden=True, max_days_ahead=60)
    add_session(client, owner, hidden["id"], at(next_monday(), 6))
    client.cookies.clear()
    assert week_of(client)["days"] == {} and client.get("/api/v1/public/page").json()["groups"] == []


def test_one_group_page(client: TestClient, owner: dict[str, str]) -> None:
    yin = add_group(client, owner, name="Yin", max_days_ahead=60)
    vin = add_group(client, owner, name="Vinyasa", max_days_ahead=60)
    add_session(client, owner, yin["id"], at(next_monday(), 18))
    add_session(client, owner, vin["id"], at(next_monday(), 6))
    client.cookies.clear()
    only = week_of(client, group="yin")
    assert only["group"]["name"] == "Yin"
    assert [s["title"] for d in only["days"].values() for s in d] == ["Yin"]
    assert (
        client.get("/api/v1/public/classes", params={"start": next_monday().isoformat(), "group": "nope"}).status_code
        == 404
    )
