"""StudioHub automations (F6, contract 2): Bookings' actions, called by the hub signed and once
per Idempotency-Key (kept with the booking), and the run carried back as `caused_by`."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
from fastapi.testclient import TestClient

from studioapps.bookings import integrations
from studioapps.bookings.config import Settings
from studioapps.bookings.db import connect

from .test_booking import CONSULT, at, next_monday
from .test_hub import BASE, IDS, KEY, KID, _b64, app, behind, person  # noqa: F401  (fixtures)

ACTIONS = "/_studio/accounts/acme/actions"


def signed(run: str = "run_01", automation: str = "Form answer to booking") -> dict[str, str]:
    issued = int(time.time())
    claims = {"aud": "bookings", "iat": issued, "exp": issued + 120, "sub": "studiohub", "run": run,
              "automation": automation}  # fmt: skip
    parts = [
        _b64(json.dumps(p, separators=(",", ":")).encode())
        for p in ({"alg": "EdDSA", "typ": "JWT", "kid": KID}, claims)
    ]
    signing_input = ".".join(parts)
    return {"Authorization": f"Bearer {signing_input}.{_b64(KEY.sign(signing_input.encode()))}"}


def act(client: TestClient, action: str, body: dict[str, Any], key: str, run: str = "run_01") -> Any:
    return client.post(f"{ACTIONS}/{action}", json=body, headers={**signed(run), "Idempotency-Key": key})


def ready(client: TestClient) -> str:
    client.patch(f"{BASE}/me", json={"time_zone": "Australia/Perth"}, headers=person())
    made = client.post(f"{BASE}/types", json=CONSULT, headers=person())
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


def booking(type_id: str, hour: int = 10) -> dict[str, Any]:
    return {
        "type_id": type_id,
        "start": at(next_monday(), hour),
        "customer": {"name": "Sam Lee", "email": "sam@example.com"},
        "answers": {"topic": "Back pain"},
    }


def outbox(settings: Settings) -> list[Any]:
    conn = connect(settings.database_path("acme"))
    try:
        return conn.execute("SELECT * FROM outbox ORDER BY id").fetchall()
    finally:
        conn.close()


def test_the_manifest_offers_the_actions(app: TestClient) -> None:  # noqa: F811
    manifest = app.get("/_studio/manifest").json()
    offered = {a["id"]: a for a in manifest["actions"]}
    assert set(offered) == {"booking.create", "booking.cancel", "people.list", "people.link"}
    assert offered["booking.create"]["roles"] == ["owner"]
    created = next(e for e in manifest["events"] if e["type"] == "booking.created")
    assert created["example"]["customer"]["email"] == "sam@example.com"


def test_book_once_per_key_and_never_twice_at_one_time(app: TestClient, behind: Settings) -> None:  # noqa: F811
    type_id = ready(app)
    assert (
        app.post(f"{ACTIONS}/booking.create", json=booking(type_id), headers={"Idempotency-Key": "k"}).status_code
        == 401
    )
    made = act(app, "booking.create", booking(type_id), "run_01:1")
    assert made.status_code == 200, made.text
    reply = made.json()
    assert reply["status"] == "confirmed" and reply["title"] == "Consultation" and reply["with"]["name"]
    assert act(app, "booking.create", booking(type_id), "run_01:1").json() == reply  # a retry: the same booking

    taken = act(app, "booking.create", booking(type_id), "run_02:1", run="run_02")
    assert taken.status_code == 422 and taken.json()["type"].endswith("slot-taken")
    found = app.get(f"{BASE}/bookings/{reply['booking_id']}", headers=person()).json()
    assert found["customer_email"] == "sam@example.com"
    assert any(h["actor"] == "automation:Form answer to booking" for h in found["history"])

    queued = [json.loads(r["payload"]) for r in outbox(behind) if r["kind"] == "hub"]
    assert queued == [{"event": "created", "caused_by": "run_01"}]

    bad = act(app, "booking.create", {**booking(type_id), "type_id": "typ_nope"}, "run_03:1")
    assert bad.status_code == 422 and bad.json()["title"] == "No booking type typ_nope"
    assert act(app, "nothing.here", {}, "run_03:2").status_code == 404


def test_cancel(app: TestClient, behind: Settings) -> None:  # noqa: F811
    type_id = ready(app)
    made = act(app, "booking.create", booking(type_id, 11), "run_01:1").json()
    gone = act(app, "booking.cancel", {"booking_id": made["booking_id"], "reason": "Refunded"}, "run_02:1", "run_02")
    assert gone.status_code == 200, gone.text
    assert gone.json() == {"booking_id": made["booking_id"], "status": "cancelled"}
    again = act(app, "booking.cancel", {"booking_id": made["booking_id"], "reason": "Refunded"}, "run_02:1", "run_02")
    assert again.json() == gone.json()  # the same key: the same answer
    twice = act(app, "booking.cancel", {"booking_id": made["booking_id"]}, "run_03:1", "run_03")
    assert twice.status_code == 422  # already cancelled
    queued = [json.loads(r["payload"]) for r in outbox(behind) if r["kind"] == "hub"]
    assert {"event": "cancelled", "caused_by": "run_02"} in queued


def test_the_event_is_contract_2_for_the_hub_and_webhooks(app: TestClient, behind: Settings) -> None:  # noqa: F811
    type_id = ready(app)
    conn = connect(behind.database_path("acme"))
    with conn:  # a webhook, as Settings → Integrations adds it (its address check needs the internet)
        conn.execute(
            "INSERT INTO webhooks (id, name, url, secret, events, active, created_at)"
            " VALUES ('whk_1', 'CRM', 'https://crm.example.com/in', 'whsec_x', '[]', 1, '2026-12-06T00:00:00Z')"
        )
    conn.close()
    act(app, "booking.create", booking(type_id), "run_01:1")
    sent: list[dict[str, Any]] = []

    def receive(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(204)

    conn = connect(behind.database_path("acme"))
    try:
        items = conn.execute("SELECT * FROM outbox WHERE kind IN ('hub', 'webhook') ORDER BY id").fetchall()
        for item in items:
            payload = json.loads(item["payload"])
            ctx = type("Ctx", (), {"settings": behind, "account": "acme"})()
            integrations.deliver(conn, ctx, item, payload, httpx.MockTransport(receive))
    finally:
        conn.close()
    to_hub, to_hook = sent[0], sent[1]
    for body in (to_hub, to_hook):
        assert body["type"] == "booking.created" and body["account"] == "acme"
        assert body["caused_by"] == "run_01" and body["data"]["customer"]["email"] == "sam@example.com"
        assert body["actor"] == {"type": "customer", "email": "sam@example.com", "name": "Sam Lee"}
    assert to_hook["event"] == "booking.created" and to_hook["booking"] == to_hook["data"]  # until 0.16


def test_people_list_and_link_for_bring_in(app: TestClient, behind: Settings) -> None:  # noqa: F811
    """StudioHub F10: the team's customers for Bring in existing contacts, and their Contact ids."""
    type_id = ready(app)
    assert act(app, "booking.create", booking(type_id), "run_01:1").status_code == 200
    listed = act(app, "people.list", {"limit": 50}, "bring:1").json()
    assert len(listed["people"]) == 1 and listed["next"] is None
    email = listed["people"][0]["email"]
    assert "contact_id" not in listed["people"][0]
    linked = act(app, "people.link", {"links": [{"email": email.upper(), "contact_id": "per_7"}]}, "bring:2")
    assert linked.json() == {"linked": 1}
    assert act(app, "people.list", {}, "bring:3").json()["people"][0]["contact_id"] == "per_7"
