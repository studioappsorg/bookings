"""0.23: classes that need a pack. Bookings asks Members (through the hub) to hold, use and
give back classes; Members asks Bookings for the timetable and to book (hubanswers.py)."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from studioapps.bookings import credits, worker
from studioapps.bookings.config import Settings
from studioapps.bookings.db import connect, transaction

from .test_booking import at, next_monday
from .test_groups import YOGA
from .test_hub import BASE, KEY, KID, _b64, person, visitor
from .test_hub import app as app
from .test_hub import behind as behind

ANSWERS = "/_studio/accounts/acme/answers"


class Members:
    """Members, as far as Bookings can tell: classes per email, held per ref."""

    def __init__(self) -> None:
        self.left: dict[str, int] = {"sarah@example.com": 2}
        self.held: dict[str, tuple[str, int]] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.down = False

    def __call__(self, url: str, *, json: dict[str, Any], headers: dict[str, str], timeout: float) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("connection refused")
        assert url.startswith("http://hub:8090/_hub/api/apps/bookings/accounts/acme/ask/members/")
        assert headers["Authorization"] == "Bearer shc_secret"
        name = url.rsplit("/", 1)[1]
        self.calls.append((name, json))
        if name == "credits.hold":
            if json["ref"] in self.held:
                return httpx.Response(200, json={"held": json["count"]})
            if self.left.get(json["email"], 0) < json["count"]:
                return httpx.Response(
                    409,
                    json={
                        "type": ".../no-credit",
                        "title": "No credits left",
                        "member": True,
                        "packs": [{"name": "5-class pack", "url": "/members/my/buy/five"}],
                    },
                )
            self.left[json["email"]] -= json["count"]
            self.held[json["ref"]] = (json["email"], json["count"])
            return httpx.Response(200, json={"held": json["count"]})
        email, n = self.held.pop(json["ref"], ("", 0))
        if name == "credits.return" and email:
            self.left[email] += n
        return httpx.Response(200, json={"done": n})


@pytest.fixture
def members(monkeypatch: pytest.MonkeyPatch) -> Members:
    found = Members()
    monkeypatch.setattr(credits, "ASK", found)
    return found


def from_members() -> dict[str, str]:
    issued = int(time.time())
    parts = [_b64(json.dumps(p, separators=(",", ":")).encode()) for p in (
        {"alg": "EdDSA", "typ": "JWT", "kid": KID},
        {"aud": "bookings", "iat": issued, "exp": issued + 120, "from": "members"},
    )]  # fmt: skip
    signing_input = ".".join(parts)
    return {"Authorization": f"Bearer {signing_input}.{_b64(KEY.sign(signing_input.encode()))}"}


def classes(app: TestClient, start: str | None = None, needs_credit: bool = True) -> dict[str, Any]:
    owner = person()
    app.patch(f"{BASE}/me", json={"time_zone": "Australia/Perth"}, headers=owner)
    kind = app.post(f"{BASE}/types", json={**YOGA, "questions": [], "needs_credit": needs_credit}, headers=owner)
    assert kind.status_code == 201, kind.text
    session = app.post(f"{BASE}/sessions", json={"type_id": kind.json()["id"], "start": start or at(next_monday(), 9)},
                       headers=owner)  # fmt: skip
    assert session.status_code == 201, session.text
    return {"type": kind.json(), "session": session.json()}


def give_place(app: TestClient, session_id: str, email: str = "sarah@example.com", **more: Any) -> Any:
    return app.post(f"{BASE}/sessions/{session_id}/places",
                    json={"customer": {"name": "Sarah Lee", "email": email}, **more}, headers=person())  # fmt: skip


def place_row(settings: Settings, booking_id: str) -> Any:
    conn = connect(settings.database_path("acme"))
    try:
        return conn.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    finally:
        conn.close()


def test_staff_booking_holds_a_class_and_cancelling_gives_it_back(
    app: TestClient,
    behind: Settings,
    members: Members,
) -> None:
    made = classes(app)
    assert made["type"]["needs_credit"] is True and made["type"]["credit_cost"] == 1
    r = give_place(app, made["session"]["id"])
    assert r.status_code == 201, r.text
    booking = r.json()
    assert members.left["sarah@example.com"] == 1 and booking["id"] in members.held
    hold = members.calls[0][1]
    assert hold["kind"] == "class" and hold["ref"] == booking["id"] and hold["detail"].startswith("Vinyasa, Mon")
    assert place_row(behind, booking["id"])["credit"] == "held"
    app.post(f"{BASE}/bookings/{booking['id']}/cancel", json={"reason": "Changed plans"}, headers=person())
    assert members.left["sarah@example.com"] == 2
    assert place_row(behind, booking["id"])["credit"] == "returned"


def test_no_classes_left_and_booking_without_one(app: TestClient, behind: Settings, members: Members) -> None:
    made = classes(app)
    members.left["sarah@example.com"] = 0
    r = give_place(app, made["session"]["id"])
    assert r.status_code == 409 and r.json()["packs"][0]["name"] == "5-class pack"
    free = give_place(app, made["session"]["id"], use_credit=False)
    assert free.status_code == 201
    assert place_row(behind, free.json()["id"])["credit"] == "waived"
    # A full class gives back the hold it just made.
    members.left["sam@example.com"] = 5
    app.patch(f"{BASE}/sessions/{made['session']['id']}", json={"capacity": 1}, headers=person())
    full = give_place(app, made["session"]["id"], email="sam@example.com")
    assert full.status_code == 409 and members.left["sam@example.com"] == 5


def test_members_down_means_try_again(app: TestClient, behind: Settings, members: Members) -> None:
    made = classes(app)
    members.down = True
    r = give_place(app, made["session"]["id"])
    assert r.status_code == 503 and r.json()["type"].endswith("/members-unavailable")


def test_late_cancels_no_shows_and_finished_classes_use_the_class(
    app: TestClient,
    behind: Settings,
    members: Members,
) -> None:
    soon = (datetime.now(UTC) + timedelta(minutes=90)).replace(second=0, microsecond=0)
    made = classes(app, start=soon.isoformat())
    members.left["sam@example.com"] = 3
    late = give_place(app, made["session"]["id"]).json()
    other = give_place(app, made["session"]["id"], email="sam@example.com").json()
    token = place_row(behind, late["id"])["manage_token"]
    r = app.post(f"/bookings/api/v1/public/manage/{token}/cancel", json={}, headers=visitor())
    assert r.status_code == 200, r.text
    assert place_row(behind, late["id"])["credit"] == "used" and members.left["sarah@example.com"] == 1
    # The class ends: Sam's class is used, once Members can be reached.
    conn = connect(behind.database_path("acme"))
    with transaction(conn):
        conn.execute("UPDATE bookings SET start_utc = ?, end_utc = ? WHERE id = ?",
                     ("2026-01-01T09:00:00Z", "2026-01-01T10:00:00Z", other["id"]))  # fmt: skip
    conn.close()
    members.down = True
    worker.run_once(behind)
    assert place_row(behind, other["id"])["credit"] == "use"
    members.down = False
    worker.run_once(behind)
    assert place_row(behind, other["id"])["credit"] == "used" and other["id"] not in members.held


def test_cancelling_the_session_gives_everyones_classes_back(
    app: TestClient,
    behind: Settings,
    members: Members,
) -> None:
    made = classes(app)
    give_place(app, made["session"]["id"])
    app.post(f"{BASE}/sessions/{made['session']['id']}/cancel", json={"reason": "Teacher unwell"}, headers=person())
    assert members.left["sarah@example.com"] == 2 and not members.held


def test_the_public_page_sends_people_to_the_member_area(
    app: TestClient,
    behind: Settings,
    members: Members,
) -> None:
    made = classes(app)
    sid = made["session"]["id"]
    page = app.get(f"/bookings/api/v1/public/sessions/{sid}", headers=visitor()).json()
    assert page["members_url"] == f"/members/my/book/{sid}"
    r = app.post(f"/bookings/api/v1/public/sessions/{sid}/book",
                 json={"name": "Sarah", "email": "sarah@example.com"}, headers=visitor())  # fmt: skip
    assert r.status_code == 409 and r.json()["type"].endswith("/members-only")


def test_members_books_lists_and_cancels_for_a_member(
    app: TestClient,
    behind: Settings,
    members: Members,
) -> None:
    made = classes(app)
    sid = made["session"]["id"]
    start = next_monday().isoformat()
    week = app.post(f"{ANSWERS}/classes.upcoming", json={"start": start, "tz": "Australia/Perth"},
                    headers=from_members()).json()  # fmt: skip
    (day,) = week["days"].values()
    assert day[0]["id"] == sid and day[0]["needs_credit"] is True and day[0]["booking_id"] is None
    assert week["cutoff_minutes"] == 120
    one = app.post(f"{ANSWERS}/classes.session", json={"session_id": sid}, headers=from_members()).json()
    assert one["id"] == sid and one["credit_cost"] == 1 and one["detail"].startswith("Vinyasa, Mon")
    nope = app.post(f"{ANSWERS}/classes.book", json={"session_id": sid, "email": "sarah@example.com", "name": "Sarah"},
                    headers=from_members())  # fmt: skip
    assert nope.status_code == 409  # Members holds the class first
    booked = app.post(f"{ANSWERS}/classes.book", headers=from_members(), json={
        "session_id": sid, "email": "sarah@example.com", "name": "Sarah", "credit_ref": "mb_1",
    })  # fmt: skip
    assert booked.status_code == 200, booked.text
    booking_id = booked.json()["booking_id"]
    assert place_row(behind, booking_id)["credit_ref"] == "mb_1"
    mine = app.post(f"{ANSWERS}/classes.mine", json={"email": "Sarah@Example.com"}, headers=from_members()).json()
    assert mine["places"][0]["booking_id"] == booking_id and mine["places"][0]["late"] is False
    again = app.post(f"{ANSWERS}/classes.upcoming", json={"start": start, "email": "sarah@example.com"},
                     headers=from_members()).json()  # fmt: skip
    assert next(iter(again["days"].values()))[0]["booking_id"] == booking_id
    gone = app.post(f"{ANSWERS}/classes.cancel", json={"booking_id": booking_id, "email": "sarah@example.com"},
                    headers=from_members())  # fmt: skip
    assert gone.json() == {"booking_id": booking_id, "late": False, "credit": "return", "credit_ref": "mb_1"}
    assert place_row(behind, booking_id)["credit"] == "returned"
    assert not [c for c in members.calls if c[0] == "credits.return"]  # Members does it itself
    other = app.post(f"{ANSWERS}/classes.cancel", json={"booking_id": booking_id, "email": "sam@example.com"},
                     headers=from_members())  # fmt: skip
    assert other.status_code == 404


def test_only_members_may_ask(app: TestClient, behind: Settings) -> None:
    from .test_hub import signed

    r = app.post(f"{ANSWERS}/classes.mine", json={"email": "sarah@example.com"}, headers=signed())
    assert r.status_code == 403
    assert {a["name"] for a in app.get("/_studio/manifest").json()["answers"]} >= {"classes.book", "classes.cancel"}


def test_members_wait_and_take_an_offered_place_with_a_class(
    app: TestClient, behind: Settings, members: Members
) -> None:
    made = classes(app)
    sid = made["session"]["id"]
    app.patch(f"{BASE}/sessions/{sid}", json={"capacity": 1}, headers=person())
    members.left["sam@example.com"] = 3
    first = give_place(app, sid, email="sam@example.com").json()
    full = app.post(f"{ANSWERS}/classes.session", json={"session_id": sid, "email": "sarah@example.com"},
                    headers=from_members()).json()  # fmt: skip
    assert full["full"] is True and full["waitlist"] is True and full["waiting"] is None
    joined = app.post(f"{ANSWERS}/classes.wait", headers=from_members(),
                      json={"session_id": sid, "email": "sarah@example.com", "name": "Sarah"})  # fmt: skip
    assert joined.status_code == 200 and joined.json()["position"] == 1
    entry_id = joined.json()["id"]
    app.post(f"{BASE}/bookings/{first['id']}/cancel", json={}, headers=person())
    mine = app.post(f"{ANSWERS}/classes.mine", json={"email": "sarah@example.com"}, headers=from_members()).json()
    (offer,) = mine["waiting"]
    assert offer["status"] == "offered" and offer["offer_until"] and offer["needs_credit"] is True
    assert offer["detail"].startswith("Vinyasa, Mon")
    nope = app.post(f"{ANSWERS}/classes.accept", json={"entry_id": entry_id, "email": "sarah@example.com"},
                    headers=from_members())  # fmt: skip
    assert nope.status_code == 409  # Members holds the class first
    took = app.post(f"{ANSWERS}/classes.accept", headers=from_members(),
                    json={"entry_id": entry_id, "email": "sarah@example.com", "credit_ref": "mb_9"})  # fmt: skip
    assert took.status_code == 200, took.text
    assert place_row(behind, took.json()["booking_id"])["credit_ref"] == "mb_9"
    gone = app.post(f"{ANSWERS}/classes.decline", json={"entry_id": entry_id, "email": "sarah@example.com"},
                    headers=from_members())  # fmt: skip
    assert gone.status_code == 409


def from_groups() -> dict[str, str]:
    issued = int(time.time())
    parts = [_b64(json.dumps(p, separators=(",", ":")).encode()) for p in (
        {"alg": "EdDSA", "typ": "JWT", "kid": KID},
        {"aud": "bookings", "iat": issued, "exp": issued + 120, "from": "groups"},
    )]  # fmt: skip
    signing_input = ".".join(parts)
    return {"Authorization": f"Bearer {signing_input}.{_b64(KEY.sign(signing_input.encode()))}"}


def test_groups_reads_the_timetable_but_never_books(app: TestClient, behind: Settings) -> None:
    """Groups shows a group's classes in its Events: the class types, and the timetable with each
    class's type. Booking stays with Members."""
    made = classes(app)
    kinds = app.post(f"{ANSWERS}/classes.types", json={}, headers=from_groups()).json()["types"]
    assert kinds == [{"id": made["type"]["id"], "title": made["type"]["name"]}]
    week = app.post(f"{ANSWERS}/classes.upcoming", json={"start": next_monday().isoformat()}, headers=from_groups())
    (day,) = week.json()["days"].values()
    assert day[0]["id"] == made["session"]["id"] and day[0]["type_id"] == made["type"]["id"]
    for question, body in (
        ("classes.book", {"session_id": made["session"]["id"], "email": "sarah@example.com", "name": "Sarah"}),
        ("classes.mine", {"email": "sarah@example.com"}),
    ):
        assert app.post(f"{ANSWERS}/{question}", json=body, headers=from_groups()).status_code == 403
