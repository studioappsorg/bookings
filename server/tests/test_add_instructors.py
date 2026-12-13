"""Adding and removing instructors from the Instructors page, in one step each."""

from __future__ import annotations

import json
from typing import Any

import httpx
from fastapi.testclient import TestClient

from studioapps.bookings.config import Settings
from studioapps.bookings.db import connect

from .conftest import FakeSMTP
from .test_groups import add_group
from .test_hub import BASE, behind, person  # noqa: F401
from .test_hub import _fresh as _fresh
from .test_hub import app as app
from .test_timetable import add_entry, today, users

ADD = "/api/v1/instructors"


def view(client: TestClient, headers: dict[str, str], base: str = "/api/v1") -> dict[str, Any]:
    return {p["name"]: p for p in client.get(f"{base}/instructors", headers=headers).json()["people"]}


def test_add_an_instructor_who_doesnt_sign_in(
    client: TestClient, with_email: dict[str, str], settings: Settings
) -> None:
    owner = with_email
    FakeSMTP.sent = []
    r = client.post(ADD, json={"name": "Mei Tan", "email": "Mei@Example.com"}, headers=owner)
    assert r.status_code == 201, r.text
    assert r.json()["problem"] == "" and not r.json()["invited"]
    mei = view(client, owner)["Mei Tan"]
    assert mei["has_link"] and mei["weekly_email"] and not mei["signs_in"]
    assert any(m["To"] == "mei@example.com" for m in FakeSMTP.sent)  # their calendar link
    # Again: already here.
    assert client.post(ADD, json={"name": "Mei", "email": "mei@example.com"}, headers=owner).status_code == 409
    # Without StudioHub, sign-ins are made in Settings › Team.
    assert client.post(ADD, json={"name": "Sam", "email": "sam@example.com", "sign_in": True},
                       headers=owner).status_code == 422  # fmt: skip


def test_remove_hands_their_classes_to_someone(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    mei = client.post(
        ADD, json={"name": "Mei Tan", "email": "mei@example.com", "send_link": False}, headers=owner
    ).json()
    group = add_group(client, owner, max_days_ahead=28)
    add_entry(client, owner, type_id=group["id"], user_id=mei["id"], weekdays=[1, 3], start_min=6 * 60,
              starts_on=today().isoformat())  # fmt: skip
    me = users(client)["Olive Owner"]
    r = client.post(f"{ADD}/{mei['id']}/remove", json={"hand_to": me}, headers=owner)
    assert r.status_code == 200, r.text
    assert r.json()["handed"] >= 7 and r.json()["needs_cover"] == 0
    assert "Mei Tan" not in view(client, owner)
    timetable = client.get("/api/v1/timetable", headers=owner).json()
    assert {e["user_id"] for e in timetable["entries"]} == {me}
    # Back again later: the same person, switched on.
    again = client.post(ADD, json={"name": "Mei Tan", "email": "mei@example.com", "send_link": False}, headers=owner)
    assert again.status_code == 201 and again.json()["id"] == mei["id"]


def test_remove_without_anyone_leaves_classes_needing_cover(client: TestClient, owner: dict[str, str]) -> None:
    mei = client.post(
        ADD, json={"name": "Mei Tan", "email": "mei@example.com", "send_link": False}, headers=owner
    ).json()
    group = add_group(client, owner, max_days_ahead=14)
    add_entry(client, owner, type_id=group["id"], user_id=mei["id"], weekdays=[2], start_min=9 * 60,
              starts_on=today().isoformat())  # fmt: skip
    r = client.post(f"{ADD}/{mei['id']}/remove", json={}, headers=owner)
    assert r.json()["handed"] == 0 and r.json()["needs_cover"] >= 1
    me = users(client)["Olive Owner"]
    assert client.post(f"{ADD}/{me}/remove", json={}, headers=owner).status_code == 409  # yourself


def hub_people(app: TestClient, answers: dict[str, httpx.Response]) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answers[request.method]

    app.app.state.hub_transport = httpx.MockTransport(handler)  # type: ignore[attr-defined]
    return seen


def test_behind_studiohub_the_hub_invites_them_and_takes_bookings_away(app: TestClient) -> None:
    me = person()
    app.get(f"{BASE}/auth/status", headers=me)  # Ada arrives from the hub
    seen = hub_people(app, {
        "PUT": httpx.Response(200, json={"user_id": "usr_mei", "status": "invited", "invited": True,
                                         "email_problem": None}),
        "DELETE": httpx.Response(204),
    })  # fmt: skip
    r = app.post(f"{BASE}/instructors", json={"name": "Mei Tan", "email": "mei@example.com", "sign_in": True,
                                              "send_link": False}, headers=me)  # fmt: skip
    assert r.status_code == 201, r.text
    assert r.json()["invited"]
    sent = json.loads(seen[0].content)
    assert seen[0].url.path == "/_hub/api/apps/bookings/accounts/acme/people"
    assert sent == {"name": "Mei Tan", "email": "mei@example.com", "role": "user", "by": "usr_ada"}
    assert view(app, me, BASE)["Mei Tan"]["invited"]

    # She accepts: the hub tells Bookings, and she's linked by email.
    from studioapps.bookings import hub, tenancy

    conn = connect(tenancy.ready(app.app.state.settings, "acme"))  # type: ignore[attr-defined]
    try:
        hub_id_before = conn.execute("SELECT id FROM users WHERE email = 'mei@example.com'").fetchone()["id"]
        hub.upsert_user(conn, "usr_mei", "mei@example.com", "Mei Tan", "user")
        conn.commit()
        assert conn.execute("SELECT id FROM users WHERE hub_user_id = 'usr_mei'").fetchone()["id"] == hub_id_before
    finally:
        conn.close()
    mei = view(app, me, BASE)["Mei Tan"]
    assert mei["signs_in"] and not mei["invited"]

    # Removed: the hub takes Bookings away (only Bookings).
    assert app.post(f"{BASE}/instructors/{mei['id']}/remove", json={}, headers=me).status_code == 200
    assert seen[-1].method == "DELETE" and seen[-1].url.path.endswith("/people/usr_mei")
    assert seen[-1].url.params["by"] == "usr_ada"


def test_the_hub_says_they_look_after_the_account(app: TestClient) -> None:
    me = person()
    app.get(f"{BASE}/auth/status", headers=me)
    hub_people(app, {"PUT": httpx.Response(200, json={"user_id": "usr_bo", "status": "active", "invited": False}),
                     "DELETE": httpx.Response(409, json={"title": "They look after the account"})})  # fmt: skip
    r = app.post(f"{BASE}/instructors", json={"name": "Bo", "email": "bo@example.com", "sign_in": True,
                                              "send_link": False}, headers=me).json()  # fmt: skip
    from studioapps.bookings import hub, tenancy

    conn = connect(tenancy.ready(app.app.state.settings, "acme"))  # type: ignore[attr-defined]
    hub.upsert_user(conn, "usr_bo", "bo@example.com", "Bo", "user")
    conn.commit()
    conn.close()
    no = app.post(f"{BASE}/instructors/{r['id']}/remove", json={}, headers=me)
    assert no.status_code == 409 and "StudioHub" in no.json()["detail"]
    assert "Bo" in view(app, me, BASE)  # nothing changed here


def test_what_the_business_calls_its_staff(client: TestClient, owner: dict[str, str]) -> None:
    org = client.get("/api/v1/organisation", headers=owner).json()
    assert (org["staff_one"], org["staff_many"]) == ("Team member", "Team members")
    changed = client.put("/api/v1/organisation", json={**org, "staff_one": "stylist", "staff_many": "  Stylists "},
                         headers=owner)  # fmt: skip
    assert changed.status_code == 200, changed.text
    assert (changed.json()["staff_one"], changed.json()["staff_many"]) == ("Stylist", "Stylists")
    assert client.get("/api/v1/auth/status").json()["user"]["organisation"]["staff_many"] == "Stylists"
    wording = {"subject": "Change of {staff}: {title}", "body": "Hi"}
    where = "/api/v1/email/templates/customer/teacher_changed/preview"
    preview = client.post(where, json=wording, headers=owner).json()
    assert preview["subject"].startswith("Change of stylist")
    assert client.put("/api/v1/organisation", json={**org, "staff_one": ""}, headers=owner).status_code == 422
