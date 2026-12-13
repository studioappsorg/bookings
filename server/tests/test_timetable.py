"""
Bookings ·
server/tests/test_timetable.py

Tests (0.19, G2): the timetable makes sessions ahead, one per date, at the same wall-clock time
across daylight saving changes; changing or ending it leaves booked sessions alone and lists
them; a date it can't make is noted once; cover, and who needs it.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from studioapps.bookings import timetable
from studioapps.bookings.config import Settings
from studioapps.bookings.db import connect

from .conftest import PASSWORD, body_of
from .test_groups import add_group, place

PERTH = ZoneInfo("Australia/Perth")


def today() -> date:
    return datetime.now(PERTH).date()


def users(client: TestClient) -> dict[str, str]:
    return {u["name"]: u["id"] for u in client.get("/api/v1/users").json()["data"]}


def add_entry(client: TestClient, headers: dict[str, str], **body: Any) -> dict[str, Any]:
    response = client.post("/api/v1/timetable", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def sessions_of(client: TestClient, days: int = 60) -> list[dict[str, Any]]:
    start = datetime.now(UTC)
    return client.get(
        "/api/v1/sessions", params={"start": start.isoformat(), "end": (start + timedelta(days=days)).isoformat()}
    ).json()["data"]


def test_the_timetable_makes_sessions_ahead(client: TestClient, owner: dict[str, str]) -> None:
    group = add_group(client, owner, max_days_ahead=28)
    me = users(client)["Olive Owner"]
    made = add_entry(
        client, owner, type_id=group["id"], user_id=me, weekdays=[1, 3], start_min=6 * 60,
        starts_on=today().isoformat(),
    )  # fmt: skip
    assert len(made["ids"]) == 2 and len(made["entries"]) == 2
    found = sessions_of(client)
    # Mondays and Wednesdays for four weeks: 8 or 9, depending on today.
    assert 7 <= len(found) <= 9 and made["made"] == len(found)
    for s in found:
        local = datetime.fromisoformat(s["start_utc"].replace("Z", "+00:00")).astimezone(PERTH)
        assert local.isoweekday() in (1, 3) and (local.hour, local.minute) == (6, 0)
        assert s["timetable_id"] in made["ids"] and s["occurs_on"] == local.date().isoformat()
    # Filling again makes nothing new.
    with_conn = client.post("/api/v1/timetable/" + made["ids"][0] + "/retry/" + today().isoformat(), headers=owner)
    assert with_conn.json()["made"] == 0
    assert len(sessions_of(client)) == len(found)


def test_the_same_wall_clock_time_across_daylight_saving(settings: Settings, client: TestClient) -> None:
    from .conftest import sign_up

    owner = sign_up(client, zone="Australia/Sydney")
    client.put(
        "/api/v1/organisation",
        json={"name": "Studio", "time_zone": "Australia/Sydney", "accent": "#2f7a68", "logo_url": "", "website": "",
              "week_starts": 1, "time_format": "24h"},
        headers=owner,
    )  # fmt: skip
    group = add_group(client, owner, max_days_ahead=365)
    me = users(client)["Olive Owner"]
    add_entry(
        client, owner, type_id=group["id"], user_id=me, weekdays=[7], start_min=9 * 60, starts_on=today().isoformat()
    )
    sydney = ZoneInfo("Australia/Sydney")
    hours = {
        datetime.fromisoformat(s["start_utc"].replace("Z", "+00:00")).astimezone(sydney).hour
        for s in sessions_of(client, 366)
    }
    offsets = {datetime.fromisoformat(s["start_utc"].replace("Z", "+00:00")).hour for s in sessions_of(client, 366)}
    assert hours == {9} and len(offsets) == 2  # 9 am all year, at two different UTC hours


def test_a_date_it_cant_make_is_noted_once(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    group = add_group(client, owner, max_days_ahead=14)
    me = users(client)["Olive Owner"]
    monday = today() + timedelta(days=(8 - today().isoweekday()) % 7 or 7)
    # Already running something else then.
    client.post(
        "/api/v1/sessions",
        json={
            "type_id": group["id"],
            "start": datetime.combine(monday, datetime.min.time(), PERTH).replace(hour=6).isoformat(),
        },
        headers=owner,
    )
    made = add_entry(
        client, owner, type_id=group["id"], user_id=me, weekdays=[1], start_min=6 * 60, starts_on=monday.isoformat()
    )
    assert made["not_made"] == 1
    skipped = client.get("/api/v1/timetable").json()["skipped"]
    assert [s["occurs_on"] for s in skipped] == [monday.isoformat()] and "booked" in skipped[0]["reason"]
    conn = connect(settings.database_path("main"))
    assert timetable.fill(conn)["skipped"] == 0  # not tried again
    conn.close()


def test_changing_it_keeps_booked_sessions(client: TestClient, owner: dict[str, str]) -> None:
    group = add_group(client, owner, max_days_ahead=21)
    me = users(client)["Olive Owner"]
    made = add_entry(
        client, owner, type_id=group["id"], user_id=me, weekdays=[2], start_min=6 * 60, starts_on=today().isoformat()
    )
    first, *rest = sessions_of(client)
    place(client, owner, first["id"], 1)
    entry_id = made["ids"][0]
    changed = client.put(
        f"/api/v1/timetable/{entry_id}",
        json={"type_id": group["id"], "user_id": me, "weekdays": [2], "start_min": 7 * 60,
              "starts_on": today().isoformat(), "apply": "future"},
        headers=owner,
    ).json()  # fmt: skip
    assert [s["id"] for s in changed["to_check"]] == [first["id"]]
    after = sessions_of(client)
    kept = next(s for s in after if s["id"] == first["id"])
    assert datetime.fromisoformat(kept["start_utc"].replace("Z", "+00:00")).astimezone(PERTH).hour == 6
    others = [s for s in after if s["id"] != first["id"]]
    assert len(others) == len(rest) and all(
        datetime.fromisoformat(s["start_utc"].replace("Z", "+00:00")).astimezone(PERTH).hour == 7 for s in others
    )
    # `new` leaves what's made alone.
    client.put(
        f"/api/v1/timetable/{entry_id}",
        json={"type_id": group["id"], "user_id": me, "weekdays": [2], "start_min": 8 * 60,
              "starts_on": today().isoformat(), "apply": "new"},
        headers=owner,
    )  # fmt: skip
    assert {s["start_utc"] for s in sessions_of(client)} == {s["start_utc"] for s in after}


def test_a_session_changed_by_hand_is_left_alone(client: TestClient, owner: dict[str, str]) -> None:
    group = add_group(client, owner, max_days_ahead=14)
    me = users(client)["Olive Owner"]
    made = add_entry(
        client, owner, type_id=group["id"], user_id=me, weekdays=[4], start_min=6 * 60, starts_on=today().isoformat()
    )
    first = sessions_of(client)[0]
    client.patch(f"/api/v1/sessions/{first['id']}", json={"capacity": 2}, headers=owner)
    result = client.put(
        f"/api/v1/timetable/{made['ids'][0]}",
        json={"type_id": group["id"], "user_id": me, "weekdays": [4], "start_min": 9 * 60,
              "starts_on": today().isoformat(), "apply": "future"},
        headers=owner,
    ).json()  # fmt: skip
    assert first["id"] in [s["id"] for s in result["to_check"]]
    assert next(s for s in sessions_of(client) if s["id"] == first["id"])["capacity"] == 2


def test_ending_and_removing(client: TestClient, owner: dict[str, str]) -> None:
    group = add_group(client, owner, max_days_ahead=35)
    me = users(client)["Olive Owner"]
    made = add_entry(
        client, owner, type_id=group["id"], user_id=me, weekdays=[5], start_min=6 * 60, starts_on=today().isoformat()
    )
    found = sessions_of(client)
    place(client, owner, found[-1]["id"], 1)
    ended = client.post(
        f"/api/v1/timetable/{made['ids'][0]}/end", json={"last_day": found[0]["occurs_on"]}, headers=owner
    ).json()
    assert [s["id"] for s in ended["to_check"]] == [found[-1]["id"]]
    left = {s["id"] for s in sessions_of(client)}
    assert left == {found[0]["id"], found[-1]["id"]}
    assert ended["entries"][0]["ends_on"] == found[0]["occurs_on"]
    removed = client.post(f"/api/v1/timetable/{made['ids'][0]}/end", json={}, headers=owner).json()
    assert removed["entries"] == []
    assert found[-1]["id"] in {s["id"] for s in sessions_of(client)}  # booked: kept


def test_cover(client: TestClient, with_email: dict[str, str], settings: Settings) -> None:
    from studioapps.bookings import worker

    from .conftest import FakeSMTP

    owner = with_email
    client.post(
        "/api/v1/users", json={"name": "Hannah", "email": "hannah@example.com", "password": PASSWORD}, headers=owner
    )
    team = users(client)
    group = add_group(client, owner, max_days_ahead=14)
    add_entry(
        client, owner, type_id=group["id"], user_id=team["Olive Owner"], weekdays=[1, 2, 3, 4, 5, 6, 7],
        start_min=18 * 60, starts_on=today().isoformat(),
    )  # fmt: skip
    first = sessions_of(client)[0]
    place(client, owner, first["id"], 1)
    # On leave: the session needs cover.
    leave = client.post(
        "/api/v1/availability/blocks",
        json={"kind": "leave", "all_day": True, "start_date": first["occurs_on"]},
        headers=owner,
    )
    assert leave.status_code == 201, leave.text
    assert client.get(f"/api/v1/sessions/{first['id']}").json()["needs_cover"] is True
    # Hannah covers; the person booked is told.
    worker.run_once(settings)
    FakeSMTP.sent.clear()
    covered = client.patch(f"/api/v1/sessions/{first['id']}", json={"user_id": team["Hannah"]}, headers=owner).json()
    assert covered["needs_cover"] is False and covered["user_name"] == "Hannah"
    worker.run_once(settings)
    told = [m for m in FakeSMTP.sent if m["To"] == "s1@example.com"]
    assert len(told) == 1 and told[0]["Subject"].startswith("Change of team member") and "Hannah" in body_of(told[0])


def test_only_the_owner_changes_the_timetable(client: TestClient, owner: dict[str, str]) -> None:
    from .conftest import log_in

    group = add_group(client, owner)
    me = users(client)["Olive Owner"]
    client.post("/api/v1/users", json={"name": "Sam", "email": "sam@example.com", "password": PASSWORD}, headers=owner)
    sam = log_in(client, "sam@example.com")
    body = {"type_id": group["id"], "user_id": me, "weekdays": [1], "start_min": 360, "starts_on": today().isoformat()}
    assert client.post("/api/v1/timetable", json=body, headers=sam).status_code == 403
    assert client.get("/api/v1/timetable").status_code == 200
