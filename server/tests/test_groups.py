"""
Bookings ·
server/tests/test_groups.py

Tests (0.18, G1): group booking types, rooms, sessions and places. A session never has more
places taken than it has (unless staff go over on purpose), even with many people at once; a
session takes its team member's and room's time; places move and cancel with their session.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient

from studioapps.bookings import bookings, sessions
from studioapps.bookings.config import Settings
from studioapps.bookings.db import connect
from studioapps.bookings.errors import ProblemError

from .conftest import PASSWORD, log_in
from .test_booking import CONSULT, add_type, at, next_monday

YOGA = {
    "name": "Vinyasa",
    "kind": "group",
    "duration": 60,
    "capacity": 3,
    "location_kind": "in_person",
    "location_value": "Main studio, 12 Hay St",
    "min_notice": 0,
}


def add_group(client: TestClient, headers: dict[str, str], **changes: Any) -> dict[str, Any]:
    return add_type(client, headers, **{**YOGA, "questions": [], **changes})


def add_session(client: TestClient, headers: dict[str, str], type_id: str, start: str, **more: Any) -> dict[str, Any]:
    response = client.post("/api/v1/sessions", json={"type_id": type_id, "start": start, **more}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def place(client: TestClient, headers: dict[str, str], session_id: str, n: int, **more: Any) -> Any:
    return client.post(
        f"/api/v1/sessions/{session_id}/places",
        json={"customer": {"name": f"Student {n}", "email": f"s{n}@example.com"}, **more},
        headers=headers,
    )


def test_a_group_type(client: TestClient, owner: dict[str, str]) -> None:
    group = add_group(client, owner, durations=[90], requires_approval=True)
    assert group["kind"] == "group" and group["capacity"] == 3 and group["waitlist"] is True
    # Everyone comes at the same time, for the same length, with no approval.
    assert group["durations"] == [] and group["requires_approval"] is False and group["allow_reschedule"] is False
    bad = client.post("/api/v1/types", json={**YOGA, "name": "Ask", "location_kind": "ask"}, headers=owner)
    assert bad.status_code == 422


def test_places_up_to_the_limit_then_full(client: TestClient, owner: dict[str, str]) -> None:
    group = add_group(client, owner)
    session = add_session(client, owner, group["id"], at(next_monday(), 6))
    assert session["capacity"] == 3 and session["booked"] == 0 and session["places_left"] == 3
    for n in range(3):
        assert place(client, owner, session["id"], n).status_code == 201
    full = place(client, owner, session["id"], 3)
    assert full.status_code == 409 and full.json()["type"].endswith("session-full")
    # Staff can go over, on purpose; the place says so.
    over = place(client, owner, session["id"], 3, over=True)
    assert over.status_code == 201 and over.json()["over"] is True
    found = client.get(f"/api/v1/sessions/{session['id']}").json()
    assert found["booked"] == 4 and found["places_left"] == 0 and len(found["places"]) == 4
    assert found["places"][0]["session_id"] == session["id"]
    assert found["places"][0]["location_value"] == "Main studio, 12 Hay St"
    # Not twice for the same person.
    again = place(client, owner, session["id"], 0, over=True)
    assert again.status_code == 409 and again.json()["type"].endswith("already-booked")


def test_a_cancelled_place_frees_it(client: TestClient, owner: dict[str, str]) -> None:
    group = add_group(client, owner, capacity=1)
    session = add_session(client, owner, group["id"], at(next_monday(), 6))
    first = place(client, owner, session["id"], 1).json()
    assert place(client, owner, session["id"], 2).status_code == 409
    assert client.post(f"/api/v1/bookings/{first['id']}/cancel", json={}, headers=owner).status_code == 200
    assert place(client, owner, session["id"], 2).status_code == 201
    # A place moves with its session, never on its own.
    moved = client.post(
        f"/api/v1/bookings/{first['id']}/reschedule", json={"start": at(next_monday(), 8)}, headers=owner
    )
    assert moved.status_code == 409


def test_many_people_one_last_place(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    """Twenty people press Book on the last place at once, each on their own connection."""
    group = add_group(client, owner, capacity=5)
    session = add_session(client, owner, group["id"], at(next_monday(), 6))
    for n in range(4):
        place(client, owner, session["id"], 100 + n)
    results: list[str] = []
    barrier = threading.Barrier(20)

    def attempt(n: int) -> None:
        conn = connect(settings.database_path("main"))
        try:
            barrier.wait()
            sessions.add_place(
                conn,
                sessions.NewPlace(
                    session_id=session["id"], customer=bookings.CustomerIn(f"Customer {n}", f"c{n}@example.com")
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
    assert results.count("booked") == 1 and results.count("session-full") == 19
    assert client.get(f"/api/v1/sessions/{session['id']}").json()["booked"] == 5


def test_the_trigger_is_the_safety_net(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    group = add_group(client, owner, capacity=1)
    session = add_session(client, owner, group["id"], at(next_monday(), 6))
    place(client, owner, session["id"], 1)
    conn = connect(settings.database_path("main"))
    row = conn.execute("SELECT * FROM bookings WHERE session_id = ?", (session["id"],)).fetchone()
    values = dict(row)
    values.update(id="bkg_sneaky", manage_token="x", customer_id=row["customer_id"])
    columns = ", ".join(values)
    try:
        conn.execute(
            f"INSERT INTO bookings ({columns}) VALUES ({', '.join('?' for _ in values)})", list(values.values())
        )
        raised = ""
    except Exception as error:
        raised = str(error)
    conn.close()
    assert "session is full" in raised


def test_a_session_takes_the_team_members_time(client: TestClient, owner: dict[str, str]) -> None:
    group = add_group(client, owner)
    consult = add_type(client, owner)
    monday = next_monday()
    add_session(client, owner, group["id"], at(monday, 10))
    # An appointment can't go on top of it...
    slots = client.get(f"/api/v1/bookings/types/{consult['id']}/slots", params={"start": monday.isoformat(), "days": 1})
    times = [t for day in slots.json()["days"].values() for t in day]
    assert at(monday, 10) not in [datetime.fromisoformat(t).isoformat() for t in times]
    taken = client.post(
        "/api/v1/bookings",
        json={
            "type_id": consult["id"],
            "start": at(monday, 10, 30),
            "customer": {"name": "Cara", "email": "cara@example.com"},
            "answers": {"topic": "x"},
            "force": True,
        },
        headers=owner,
    )
    assert taken.status_code == 409
    # ...nor another session.
    clash = client.post("/api/v1/sessions", json={"type_id": group["id"], "start": at(monday, 10, 30)}, headers=owner)
    assert clash.status_code == 409 and clash.json()["type"].endswith("time-taken")
    # But places in it don't take anyone's time: the session can fill up.
    session = client.get("/api/v1/sessions").json()["data"][0]
    for n in range(3):
        assert place(client, owner, session["id"], n).status_code == 201


def test_rooms(client: TestClient, owner: dict[str, str]) -> None:
    main = client.post("/api/v1/rooms", json={"name": "Main studio", "capacity": 20}, headers=owner).json()
    small = client.post("/api/v1/rooms", json={"name": "Small studio", "capacity": 2}, headers=owner).json()
    assert [r["name"] for r in client.get("/api/v1/rooms").json()["data"]] == ["Main studio", "Small studio"]
    group = add_group(client, owner, capacity=10)
    monday = next_monday()
    # The room's size caps the places, unless more are asked for (then it's refused).
    in_small = add_session(client, owner, group["id"], at(monday, 9), room_id=small["id"])
    assert in_small["capacity"] == 2 and in_small["room_name"] == "Small studio"
    big = client.post(
        "/api/v1/sessions",
        json={"type_id": group["id"], "start": at(monday, 12), "room_id": small["id"], "capacity": 5},
        headers=owner,
    )
    assert big.status_code == 422
    # One session in a room at a time, even with different people running them.
    client.post("/api/v1/users", json={"name": "Sam", "email": "sam@example.com", "password": PASSWORD}, headers=owner)
    sam = next(u for u in client.get("/api/v1/users").json()["data"] if u["name"] == "Sam")
    clash = client.post(
        "/api/v1/sessions",
        json={"type_id": group["id"], "start": at(monday, 9, 30), "room_id": small["id"], "user_id": sam["id"]},
        headers=owner,
    )
    assert clash.status_code == 409 and clash.json()["type"].endswith("room-in-use")
    elsewhere = add_session(client, owner, group["id"], at(monday, 9, 30), room_id=main["id"], user_id=sam["id"])
    assert elsewhere["user_name"] == "Sam" and elsewhere["capacity"] == 10
    # Shrinking a room lists the sessions with more places than it now holds.
    shrunk = client.put(f"/api/v1/rooms/{main['id']}", json={"name": "Main studio", "capacity": 8}, headers=owner)
    assert [s["id"] for s in shrunk.json()["too_small"]] == [elsewhere["id"]]
    # Removing a room leaves its sessions running, with no room.
    assert client.delete(f"/api/v1/rooms/{small['id']}", headers=owner).status_code == 204
    assert client.get(f"/api/v1/sessions/{in_small['id']}").json()["room_id"] is None


def test_moving_a_session_moves_its_places(client: TestClient, owner: dict[str, str]) -> None:
    group = add_group(client, owner)
    monday = next_monday()
    session = add_session(client, owner, group["id"], at(monday, 6))
    booked = place(client, owner, session["id"], 1).json()
    client.post("/api/v1/users", json={"name": "Sam", "email": "sam@example.com", "password": PASSWORD}, headers=owner)
    sam = next(u for u in client.get("/api/v1/users").json()["data"] if u["name"] == "Sam")
    changed = client.patch(
        f"/api/v1/sessions/{session['id']}",
        json={"start": at(monday, 7), "user_id": sam["id"], "capacity": 1, "note": "Bring a mat"},
        headers=owner,
    ).json()
    assert changed["user_name"] == "Sam" and changed["note"] == "Bring a mat" and changed["over"] == 0
    after = client.get(f"/api/v1/bookings/{booked['id']}").json()
    assert datetime.fromisoformat(after["start_utc"].replace("Z", "+00:00")) == datetime.fromisoformat(at(monday, 7))
    assert after["user_id"] == sam["id"]
    # Fewer places than people booked: allowed, and said.
    place(client, owner, session["id"], 2, over=True)
    fewer = client.patch(f"/api/v1/sessions/{session['id']}", json={"capacity": 1}, headers=owner).json()
    assert fewer["over"] == 1


def test_cancelling_a_session_cancels_its_places(client: TestClient, with_email: dict[str, str]) -> None:
    owner = with_email
    group = add_group(client, owner)
    session = add_session(client, owner, group["id"], at(next_monday(), 6))
    ids = [place(client, owner, session["id"], n).json()["id"] for n in range(2)]
    done = client.post(f"/api/v1/sessions/{session['id']}/cancel", json={"reason": "Teacher unwell"}, headers=owner)
    assert done.json()["places_cancelled"] == 2 and done.json()["status"] == "cancelled"
    for booking_id in ids:
        found = client.get(f"/api/v1/bookings/{booking_id}").json()
        assert found["status"] == "cancelled" and found["cancel_reason"] == "Teacher unwell"
    assert client.get("/api/v1/sessions").json()["data"] == []
    assert len(client.get("/api/v1/sessions", params={"include_cancelled": True}).json()["data"]) == 1
    # The team member's time is free again.
    add_session(client, owner, group["id"], at(next_monday(), 6))
    assert place(client, owner, session["id"], 9).status_code == 409


def test_only_appointment_types_book_appointments(client: TestClient, owner: dict[str, str]) -> None:
    group = add_group(client, owner)
    consult = add_type(client, owner)
    wrong = client.post(
        "/api/v1/sessions", json={"type_id": consult["id"], "start": at(next_monday(), 6)}, headers=owner
    )
    assert wrong.status_code == 422
    # A type with upcoming sessions can't become an appointment type.
    add_session(client, owner, group["id"], at(next_monday(), 6))
    body = {**YOGA, "questions": [], "kind": "appointment"}
    assert client.put(f"/api/v1/types/{group['id']}", json=body, headers=owner).status_code == 409


def test_team_members_see_and_run_their_own(client: TestClient, owner: dict[str, str]) -> None:
    """With the team calendar switched off."""
    group = add_group(client, owner)
    session = add_session(client, owner, group["id"], at(next_monday(), 6))
    client.post("/api/v1/users", json={"name": "Sam", "email": "sam@example.com", "password": PASSWORD}, headers=owner)
    org = client.get("/api/v1/organisation").json()
    client.put("/api/v1/organisation", json={**org, "team_calendar": "own"}, headers=owner).raise_for_status()
    sam = log_in(client, "sam@example.com")
    assert client.get("/api/v1/sessions").json()["data"] == []
    assert client.get(f"/api/v1/sessions/{session['id']}").status_code == 404
    assert (
        client.post(
            "/api/v1/sessions", json={"type_id": group["id"], "start": at(next_monday(), 8)}, headers=sam
        ).status_code
        == 403
    )
    mine = add_group(client, sam, name="Yin")
    own = add_session(client, sam, mine["id"], at(next_monday(), 18))
    assert [s["id"] for s in client.get("/api/v1/sessions").json()["data"]] == [own["id"]]


def test_a_session_can_be_found_a_week_ahead(client: TestClient, owner: dict[str, str]) -> None:
    group = add_group(client, owner)
    start = datetime.fromisoformat(at(next_monday(), 6))
    add_session(client, owner, group["id"], start.isoformat())
    week = client.get(
        "/api/v1/sessions",
        params={"start": (start - timedelta(days=1)).isoformat(), "end": (start + timedelta(days=6)).isoformat()},
    ).json()["data"]
    assert len(week) == 1 and week[0]["title"] == "Vinyasa" and week[0]["booked"] == 0


def test_appointments_are_unchanged(client: TestClient, owner: dict[str, str]) -> None:
    consult = add_type(client, owner)
    assert consult["kind"] == "appointment"
    assert CONSULT["name"] == consult["name"]


def test_places_stay_out_of_the_appointment_list_and_feeds(client: TestClient, owner: dict[str, str]) -> None:
    group = add_group(client, owner)
    session = add_session(client, owner, group["id"], at(next_monday(), 6))
    booked = place(client, owner, session["id"], 1).json()
    assert client.get("/api/v1/bookings").json()["data"] == []
    assert [b["id"] for b in client.get("/api/v1/bookings", params={"places": True}).json()["data"]] == [booked["id"]]
    customer = booked["customer_id"]
    assert len(client.get("/api/v1/bookings", params={"customer_id": customer}).json()["data"]) == 1
    feed = client.get("/api/v1/calendars/feed").json()["url"]
    text = client.get(feed.split("booking.test", 1)[-1]).text
    assert "Vinyasa (1/3)" in text and text.count("BEGIN:VEVENT") == 1


def test_when_someone_leaves_their_sessions_move_too(client: TestClient, owner: dict[str, str]) -> None:
    client.post("/api/v1/users", json={"name": "Sam", "email": "sam@example.com", "password": PASSWORD}, headers=owner)
    sam = next(u for u in client.get("/api/v1/users").json()["data"] if u["name"] == "Sam")
    me = next(u for u in client.get("/api/v1/users").json()["data"] if u["name"] != "Sam")
    group = add_group(client, owner)
    session = add_session(client, owner, group["id"], at(next_monday(), 6), user_id=sam["id"])
    booked = place(client, owner, session["id"], 1).json()
    moved = client.post("/api/v1/bookings/reassign", json={"from_user": sam["id"], "to_user": me["id"]}, headers=owner)
    assert moved.json() == {"moved": [session["id"]], "not_moved": []}
    assert client.get(f"/api/v1/bookings/{booked['id']}").json()["user_id"] == me["id"]


def test_a_place_is_emailed_like_a_booking(client: TestClient, with_email: dict[str, str], settings: Settings) -> None:
    from studioapps.bookings import worker

    from .conftest import FakeSMTP, body_of

    group = add_group(client, with_email, instructions="Bring a mat.")
    session = add_session(client, with_email, group["id"], at(next_monday(), 6))
    place(client, with_email, session["id"], 1)
    worker.run_once(settings)
    sent = [m for m in FakeSMTP.sent if m["To"] == "s1@example.com"]
    assert len(sent) == 1 and sent[0]["Subject"].startswith("Booked: Vinyasa on ")
    assert "Bring a mat." in body_of(sent[0]) and "Main studio, 12 Hay St" in body_of(sent[0])
    # Moving the session tells them.
    client.patch(f"/api/v1/sessions/{session['id']}", json={"start": at(next_monday(), 7)}, headers=with_email)
    worker.run_once(settings)
    moved = [m for m in FakeSMTP.sent if m["To"] == "s1@example.com"]
    assert len(moved) == 2, [m["Subject"] for m in moved]
    assert moved[1]["Subject"].startswith("Moved: Vinyasa")
