"""The team calendar: what the owner, a manager and a team member see and change of each other's
bookings, and Who's free (for someone taking a call)."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from .conftest import PASSWORD, log_in
from .test_booking import CONSULT, add_type, at, book, next_monday


def team(client: TestClient, owner: dict[str, str]) -> dict[str, Any]:
    """Sam (a team member) and Mia (a manager), each with their own appointment type; one booking
    with the owner on Monday at 10."""
    for name, role in (("Sam", "user"), ("Mia", "manager")):
        r = client.post(
            "/api/v1/users",
            json={"name": name, "email": f"{name.lower()}@example.com", "password": PASSWORD, "role": role},
            headers=owner,
        )
        assert r.status_code == 201, r.text
    kind = add_type(client, owner)
    booked = book(client, at(next_monday(), 10))
    assert booked.status_code == 201, booked.text
    found = client.get("/api/v1/bookings", headers=owner).json()["data"]
    return {"kind": kind, "booking": found[0]}


def test_a_team_member_sees_everyone_but_changes_only_their_own(client: TestClient, owner: dict[str, str]) -> None:
    made = team(client, owner)
    sam = log_in(client, "sam@example.com")
    assert client.get("/api/v1/auth/me").json()["user"]["role"] == "user"
    listed = client.get("/api/v1/bookings").json()["data"]
    assert [b["id"] for b in listed] == [made["booking"]["id"]]  # the owner's, on the team calendar
    one = client.get(f"/api/v1/bookings/{made['booking']['id']}").json()
    assert one["can_change"] is False
    assert client.post(f"/api/v1/bookings/{made['booking']['id']}/cancel", json={}, headers=sam).status_code == 404
    assert client.get("/api/v1/customers").json()["data"]  # they can look a caller up
    # Free times: they see the owner's, but can't book them for a customer.
    free = client.get(f"/api/v1/bookings/free?day={next_monday().isoformat()}").json()
    owners = next(p for p in free["people"] if p["name"] != "Sam")
    assert owners["can_book"] is False and owners["types"][0]["times"]
    start = owners["types"][0]["times"][0]
    customer = {"name": "Cara", "email": "cara2@example.com"}
    r = client.post(
        "/api/v1/bookings", json={"type_id": made["kind"]["id"], "start": start, "customer": customer}, headers=sam
    )
    assert r.status_code == 403


def test_a_manager_runs_everyones_bookings_but_not_the_settings(client: TestClient, owner: dict[str, str]) -> None:
    made = team(client, owner)
    mia = log_in(client, "mia@example.com")
    assert client.get("/api/v1/auth/me").json()["user"]["role"] == "manager"
    free = client.get(f"/api/v1/bookings/free?day={next_monday().isoformat()}").json()
    owners = next(p for p in free["people"] if p["types"])
    assert owners["can_book"] is True
    taken = {made["booking"]["start_utc"]}
    start = next(t for t in owners["types"][0]["times"] if t not in taken)
    customer = {"name": "Dan", "email": "dan@example.com"}
    r = client.post(
        "/api/v1/bookings", json={"type_id": made["kind"]["id"], "start": start, "customer": customer}, headers=mia
    )
    assert r.status_code == 201, r.text
    assert client.get(f"/api/v1/bookings/{r.json()['id']}").json()["can_change"] is True
    assert client.post(f"/api/v1/bookings/{made['booking']['id']}/cancel", json={}, headers=mia).status_code == 200
    assert client.get("/api/v1/bookings/pending").status_code == 200
    # Not the organisation's settings, nor the team.
    org = client.get("/api/v1/organisation").json()
    assert client.put("/api/v1/organisation", json={**org, "team_calendar": "own"}, headers=mia).status_code == 403
    assert (
        client.post(
            "/api/v1/users", json={"name": "X", "email": "x@example.com", "password": PASSWORD}, headers=mia
        ).status_code
        == 403
    )


def test_the_owner_can_keep_calendars_private(client: TestClient, owner: dict[str, str]) -> None:
    made = team(client, owner)
    org = client.get("/api/v1/organisation").json()
    assert org["team_calendar"] == "everyone"
    client.put("/api/v1/organisation", json={**org, "team_calendar": "own"}, headers=owner).raise_for_status()
    log_in(client, "sam@example.com")
    assert client.get("/api/v1/bookings").json()["data"] == []
    assert client.get(f"/api/v1/bookings/{made['booking']['id']}").status_code == 404
    free = client.get(f"/api/v1/bookings/free?day={next_monday().isoformat()}").json()
    assert [p["name"] for p in free["people"]] in ([], ["Sam"])
    # A manager still sees everyone's.
    log_in(client, "mia@example.com")
    assert [b["id"] for b in client.get("/api/v1/bookings").json()["data"]] == [made["booking"]["id"]]


def test_a_role_from_studiohub_or_a_change_keeps(client: TestClient, owner: dict[str, str]) -> None:
    team(client, owner)
    users = {u["name"]: u for u in client.get("/api/v1/users").json()["data"]}
    assert users["Mia"]["role"] == "manager" and users["Sam"]["role"] == "user"
    r = client.patch(f"/api/v1/users/{users['Sam']['id']}", json={"role": "manager"}, headers=owner)
    assert r.status_code == 200, r.text
    users = {u["name"]: u for u in client.get("/api/v1/users").json()["data"]}
    assert users["Sam"]["role"] == "manager"
    assert CONSULT["name"]
