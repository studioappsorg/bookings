"""0.32: Inbox's calendars, behind StudioHub (inbox_link.py). Appointments and classes go on the
person's Inbox calendar and come off again; their busy times in Inbox stop customers booking over
them."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from studioapps.bookings import inbox_link
from studioapps.bookings.config import Settings
from studioapps.bookings.db import connect

from .test_booking import CONSULT, at, next_monday
from .test_groups import YOGA
from .test_hub import BASE, person, visitor
from .test_hub import app as app
from .test_hub import behind as behind


class Inbox:
    """Inbox, as far as Bookings can tell: each person's calendar, and their own busy times."""

    def __init__(self) -> None:
        self.calendars: dict[str, dict[str, dict[str, Any]]] = {}
        self.busy: dict[str, list[dict[str, str]]] = {}
        self.calls: list[str] = []
        self.there = True

    def __call__(self, url: str, *, json: dict[str, Any], headers: dict[str, str], timeout: float) -> httpx.Response:
        if not self.there:
            return httpx.Response(404, json={"type": ".../not-found", "title": "There's no inbox app here"})
        assert url.startswith("http://hub:8090/_hub/api/apps/bookings/accounts/acme/ask/inbox/")
        name = url.rsplit("/", 1)[1]
        self.calls.append(name)
        if name == "calendar.put":
            if json["email"] == "nobody@example.com":
                return httpx.Response(404, json={"type": ".../no-mailbox", "title": "No mailbox"})
            self.calendars.setdefault(json["email"], {})[json["ref"]] = json
            return httpx.Response(200, json={"ok": True})
        if name == "calendar.remove":
            self.calendars.get(json["email"], {}).pop(json["ref"], None)
            return httpx.Response(200, json={"removed": True})
        assert name == "calendar.busy"
        return httpx.Response(200, json={"busy": {p["email"]: self.busy.get(p["email"]) for p in json["people"]}})


@pytest.fixture
def inbox(monkeypatch: pytest.MonkeyPatch) -> Inbox:
    found = Inbox()
    monkeypatch.setattr(inbox_link, "ASK", found)
    return found


def sync(behind: Settings, moment: datetime | None = None) -> dict[str, int]:
    conn = connect(behind.database_path("acme"))
    try:
        return inbox_link.sync(conn, behind, "acme", moment)
    finally:
        conn.close()


def test_appointments_and_classes_go_on_the_inbox_calendar(app: TestClient, behind: Settings, inbox: Inbox) -> None:
    owner = person()
    app.patch(f"{BASE}/me", json={"time_zone": "Australia/Perth"}, headers=owner)
    assert app.post(f"{BASE}/types", json=CONSULT, headers=owner).status_code == 201
    monday = next_monday()
    body = {"start": at(monday, 10), "name": "Cara Customer", "email": "cara@example.com",
            "time_zone": "Australia/Perth", "answers": {"topic": "My chart", "first": "Yes"}}  # fmt: skip
    made = app.post(f"{BASE}/public/users/ada-lovelace/types/consultation/book", json=body, headers=visitor())
    assert made.status_code == 201, made.text
    kind = app.post(f"{BASE}/types", json={**YOGA, "questions": []}, headers=owner).json()
    session = app.post(f"{BASE}/sessions", json={"type_id": kind["id"], "start": at(monday, 7)}, headers=owner).json()

    counts = sync(behind)
    assert counts["calendar_changes"] == 2
    mine = inbox.calendars["ada@example.com"]
    appointment = next(e for e in mine.values() if e["title"] == "Consultation with Cara Customer")
    assert appointment["location"] == "12 Hay St, Perth" and appointment["start"].endswith("Z")
    assert mine[session["id"]]["title"].startswith("Teaching: ")
    # Nothing changed, nothing sent again (busy times aren't due yet either).
    before = len(inbox.calls)
    assert sync(behind)["calendar_changes"] == 0 and len(inbox.calls) == before

    # Cancelled, it comes off.
    token = made.json()["token"]
    assert app.post(f"{BASE}/public/manage/{token}/cancel", json={}, headers=visitor()).status_code == 200
    sync(behind)
    assert [e["title"] for e in inbox.calendars["ada@example.com"].values()] == [mine[session["id"]]["title"]]
    # Long past, it stays: history isn't rewritten.
    later = datetime.now(UTC) + timedelta(days=30)
    sync(behind, later)
    assert session["id"] in inbox.calendars["ada@example.com"]


def test_busy_in_inbox_is_busy_here(app: TestClient, behind: Settings, inbox: Inbox) -> None:
    owner = person()
    app.patch(f"{BASE}/me", json={"time_zone": "Australia/Perth"}, headers=owner)
    app.post(f"{BASE}/types", json=CONSULT, headers=owner)
    monday = next_monday()
    url = f"{BASE}/public/users/ada-lovelace/types/consultation/slots?start={monday}&end={monday}&tz=Australia/Perth"
    free = len(app.get(url, headers=visitor()).json()["days"][monday.isoformat()])
    # A dentist's appointment in Ada's own Inbox calendar, 12:00 to 14:00 Perth time.
    inbox.busy["ada@example.com"] = [
        {"start": (datetime.fromisoformat(at(monday, 12))).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
         "end": (datetime.fromisoformat(at(monday, 14))).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")},
    ]  # fmt: skip
    assert sync(behind)["busy_times"] == 1
    assert len(app.get(url, headers=visitor()).json()["days"][monday.isoformat()]) == free - 2


def test_no_inbox_no_trouble(app: TestClient, behind: Settings, inbox: Inbox) -> None:
    inbox.there = False
    app.patch(f"{BASE}/me", json={"time_zone": "Australia/Perth"}, headers=person())
    kind = app.post(f"{BASE}/types", json={**YOGA, "questions": []}, headers=person()).json()
    app.post(f"{BASE}/sessions", json={"type_id": kind["id"], "start": at(next_monday(), 7)}, headers=person())
    assert sync(behind) == {"calendar_changes": 0, "busy_times": 0}
    conn = connect(behind.database_path("acme"))
    state = conn.execute("SELECT * FROM inbox_state").fetchone()
    conn.close()
    assert state["wait_until"] and "inbox" in state["last_error"].lower()
    # It waits, then tries again once Inbox is there.
    inbox.there = True
    assert sync(behind) == {}
    assert sync(behind, datetime.now(UTC) + timedelta(minutes=11))["calendar_changes"] == 1
