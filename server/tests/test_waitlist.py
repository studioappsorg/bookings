"""0.24: waiting lists. A place that comes free is offered to the first in line until a deadline,
and kept for them meanwhile."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient

from studioapps.bookings import waitlist
from studioapps.bookings.config import Settings
from studioapps.bookings.db import connect, transaction

from .conftest import FakeSMTP
from .test_booking import at, next_monday
from .test_groups import add_group, add_session, place
from .test_notifications import run_worker

PUBLIC = "/api/v1/public"


def full_class(client: TestClient, owner: dict[str, str], start: str | None = None) -> dict[str, Any]:
    group = add_group(client, owner, capacity=1, max_days_ahead=60)
    session = add_session(client, owner, group["id"], start or at(next_monday(), 6))
    first = place(client, owner, session["id"], 1).json()
    return {"group": group, "session": session, "first": first}


def public(client: TestClient) -> TestClient:
    """Someone on the public pages: no staff sign-in."""
    return TestClient(client.app, base_url=str(client.base_url))


def wait(client: TestClient, session_id: str, name: str) -> Any:
    return public(client).post(
        f"{PUBLIC}/sessions/{session_id}/wait", json={"name": name, "email": f"{name.lower()}@example.com"}
    )


def entry(settings: Settings, email: str) -> Any:
    conn = connect(settings.database_path("main"))
    try:
        return conn.execute(
            "SELECT w.* FROM waitlist w JOIN customers c ON c.id = w.customer_id WHERE c.email = ?", (email,)
        ).fetchone()
    finally:
        conn.close()


def test_joining_and_a_freed_place_going_to_the_first_in_line(
    client: TestClient, with_email: dict[str, str], settings: Settings
) -> None:
    made = full_class(client, with_email)
    sid = made["session"]["id"]
    shown = public(client).get(f"{PUBLIC}/sessions/{sid}").json()
    assert shown["full"] and shown["waitlist"] is True
    ann = wait(client, sid, "Ann")
    assert ann.status_code == 201 and ann.json()["position"] == 1 and ann.json()["status"] == "waiting"
    assert wait(client, sid, "Ann").json()["id"] == ann.json()["id"]  # once is enough
    assert wait(client, sid, "Ben").json()["position"] == 2
    roster = client.get(f"/api/v1/sessions/{sid}", headers=with_email).json()
    assert [w["name"] for w in roster["waitlist"]] == ["Ann", "Ben"]

    client.post(f"/api/v1/bookings/{made['first']['id']}/cancel", json={}, headers=with_email)
    first = entry(settings, "ann@example.com")
    assert first["status"] == "offered" and first["offer_until"]
    # The place is kept for Ann: Cara can't book it, and it still shows as full.
    cara = public(client).post(f"{PUBLIC}/sessions/{sid}/book", json={"name": "Cara", "email": "cara@example.com"})
    assert cara.status_code == 409 and cara.json()["type"].endswith("session-full")
    assert public(client).get(f"{PUBLIC}/sessions/{sid}").json()["full"] is True

    FakeSMTP.sent = []
    run_worker(settings)
    offer = next(m for m in FakeSMTP.sent if m["To"] == "ann@example.com")
    assert offer["Subject"].startswith("A place is free: Vinyasa")
    text = offer.get_body(("plain",))
    assert text is not None and f"/book/offer/{first['token']}" in text.get_content()

    seen = public(client).get(f"{PUBLIC}/offers/{first['token']}").json()
    assert seen["status"] == "offered" and seen["session"]["title"] == "Vinyasa"
    took = public(client).post(f"{PUBLIC}/offers/{first['token']}/accept")
    assert took.status_code == 201, took.text
    assert entry(settings, "ann@example.com")["status"] == "booked"
    again = public(client).post(f"{PUBLIC}/offers/{first['token']}/accept")
    assert again.status_code == 409


def test_declining_or_letting_it_lapse_offers_it_to_the_next(
    client: TestClient, with_email: dict[str, str], settings: Settings
) -> None:
    made = full_class(client, with_email)
    sid = made["session"]["id"]
    for name in ("Ann", "Ben", "Col"):
        wait(client, sid, name)
    client.post(f"/api/v1/bookings/{made['first']['id']}/cancel", json={}, headers=with_email)
    ann = entry(settings, "ann@example.com")
    assert public(client).post(f"{PUBLIC}/offers/{ann['token']}/decline").json() == {"status": "declined"}
    ben = entry(settings, "ben@example.com")
    assert ben["status"] == "offered"
    conn = connect(settings.database_path("main"))
    with transaction(conn):
        conn.execute("UPDATE waitlist SET offer_until = ? WHERE id = ?", ("2020-01-01T00:00:00Z", ben["id"]))
    conn.close()
    run_worker(settings)
    assert entry(settings, "ben@example.com")["status"] == "expired"
    assert entry(settings, "col@example.com")["status"] == "offered"
    late = public(client).post(f"{PUBLIC}/offers/{ben['token']}/accept")
    assert late.status_code == 410 and late.json()["type"].endswith("offer-gone")


def test_the_deadline_leaves_time_for_the_next_and_none_at_the_last_minute(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    soon = (datetime.now(UTC) + timedelta(minutes=60)).replace(second=0, microsecond=0)
    made = full_class(client, owner, start=soon.isoformat())
    sid = made["session"]["id"]
    client.post(f"/api/v1/sessions/{sid}/waitlist", json={"customer": {"name": "Ann", "email": "ann@example.com"}},
                headers=owner)  # fmt: skip
    client.post(f"/api/v1/bookings/{made['first']['id']}/cancel", json={}, headers=owner)
    ann = entry(settings, "ann@example.com")
    until = datetime.fromisoformat(ann["offer_until"].replace("Z", "+00:00"))
    assert timedelta(minutes=25) < until - datetime.now(UTC) <= timedelta(minutes=31)  # half the hour left
    conn = connect(settings.database_path("main"))
    with transaction(conn):
        conn.execute("UPDATE waitlist SET status = 'waiting', offer_until = NULL WHERE id = ?", (ann["id"],))
        offered = waitlist.offer_next(conn, sid, soon - timedelta(minutes=10))
    conn.close()
    assert offered == 0  # ten minutes before: too late to offer


def test_leaving_and_staff_removing(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    made = full_class(client, owner)
    sid = made["session"]["id"]
    wait(client, sid, "Ann")
    ben = wait(client, sid, "Ben").json()
    ann = entry(settings, "ann@example.com")
    assert public(client).post(f"{PUBLIC}/offers/{ann['token']}/leave").json() == {"status": "left"}
    r = client.delete(f"/api/v1/sessions/{sid}/waitlist/{ben['id']}", headers=owner)
    assert r.status_code == 204
    assert client.get(f"/api/v1/sessions/{sid}", headers=owner).json()["waitlist"] == []


def test_not_full_or_no_list(client: TestClient, owner: dict[str, str]) -> None:
    group = add_group(client, owner, capacity=3, max_days_ahead=60)
    session = add_session(client, owner, group["id"], at(next_monday(), 6))
    assert wait(client, session["id"], "Ann").json()["type"].endswith("not-full")
    closed = add_group(client, owner, capacity=1, max_days_ahead=60, waitlist=False, slug="no-list")
    other = add_session(client, owner, closed["id"], at(next_monday(), 8))
    place(client, owner, other["id"], 1)
    assert wait(client, other["id"], "Ann").json()["type"].endswith("no-waitlist")


def test_a_cancelled_session_closes_its_list(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    made = full_class(client, owner)
    wait(client, made["session"]["id"], "Ann")
    client.post(f"/api/v1/sessions/{made['session']['id']}/cancel", json={}, headers=owner)
    assert entry(settings, "ann@example.com")["status"] == "closed"
