"""
Bookings ·
server/tests/test_hub.py

Behind StudioHub: sign-in and the account come from the gateway, and only from it; each
account's bookings are in the hub's account folder and each request sees only its own account;
customers' pages work with nobody signed in; logging in and managing people are the hub's; and
the hub's own calls are signed.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient

from studioapps.bookings import hub, people, tenancy
from studioapps.bookings.app import create_app
from studioapps.bookings.config import Settings
from studioapps.bookings.db import connect, transaction

from .conftest import PASSWORD
from .test_booking import CONSULT, at, next_monday

KEY = Ed25519PrivateKey.generate()
KID = "kid_test"
CSRF = "hub-csrf-token"
IDS = {"acme": "acc_01JACMEBAKERY0000000000000", "zenith": "acc_01JZENITHSHOP000000000000"}
HUB_USERS: dict[str, Any] = {"users": []}
BASE = "/bookings/api/v1"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def token(aud: str = "bookings", exp_in: int = 120, key: Ed25519PrivateKey = KEY) -> str:
    """A token the way StudioHub signs its calls (studiohub/jws.py)."""
    issued = int(time.time())
    parts = [
        _b64(json.dumps(p, separators=(",", ":")).encode())
        for p in ({"alg": "EdDSA", "typ": "JWT", "kid": KID}, {"aud": aud, "iat": issued, "exp": issued + exp_in})
    ]
    signing_input = ".".join(parts)
    return f"{signing_input}.{_b64(key.sign(signing_input.encode()))}"


def signed() -> dict[str, str]:
    return {"Authorization": f"Bearer {token()}"}


def visitor(account: str = "acme") -> dict[str, str]:
    """What the gateway sends for a public page: the account, and nobody signed in."""
    return {"X-Studio-Account": account, "X-Studio-Account-Id": IDS[account]}


def person(
    account: str = "acme", user: str = "usr_ada", role: str = "owner", email: str = "Ada@Example.com"
) -> dict[str, str]:
    """The headers the gateway adds for a signed-in person, and the security token the page
    sends back on changes (which the gateway has already checked)."""
    return {
        **visitor(account),
        "X-Studio-User": user,
        "X-Studio-Email": email,
        "X-Studio-Name": "Ada%20Lovelace" if user == "usr_ada" else "Ben%20Baker",
        "X-Studio-Role": role,
        "X-Studio-Csrf": CSRF,
        "X-CSRF-Token": CSRF,
    }


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    tenancy.forget_migrations()
    yield
    hub._ready.clear()
    HUB_USERS["users"] = []


@pytest.fixture
def behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    jwks = {"keys": [{"kty": "OKP", "crv": "Ed25519", "kid": KID,
                      "x": _b64(KEY.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))}]}  # fmt: skip

    def fake_hub(url: str, credential: str = "") -> dict[str, Any]:
        if url == "http://hub:8090/.well-known/jwks.json":
            return jwks
        assert credential == "shc_secret"
        assert url == "http://hub:8090/_hub/api/apps/bookings/accounts/acme/users"
        return HUB_USERS

    monkeypatch.setattr(hub, "_get_json", fake_hub)
    monkeypatch.setattr(hub, "report_started", lambda settings: None)
    return Settings(
        data_dir=tmp_path / "data",
        base_url="https://{account}.getstudioapps.test/bookings",
        hub=True,
        base_path="/bookings",
        hub_url="http://hub:8090",
        app_credential="shc_secret",
        gateway_ips=("testclient",),
        worker=False,
    )


@pytest.fixture
def app(behind: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(behind), base_url="http://bookings-app:8080") as client:
        yield client


def test_settings_from_the_hub(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name, value in {
        "STUDIO_HUB": "on",
        "STUDIO_BASE_PATH": "/bookings",
        "STUDIO_GATEWAY_IPS": "172.31.250.2, 10.0.0.9",
        "STUDIO_HUB_URL": "http://studiohub-app:8090/",
        "STUDIO_APP_CREDENTIAL": "shc_x",
        "BOOKINGS_BASE_URL": "https://studio.acme.test/bookings",
        "BOOKINGS_HOSTED": "1",  # ignored: the hub decides
        "BOOKINGS_DATA_DIR": str(tmp_path),
    }.items():
        monkeypatch.setenv(name, value)
    settings = Settings.from_env()
    assert settings.hub and not settings.hosted and settings.base_path == "/bookings"
    assert settings.gateway_ips == ("172.31.250.2", "10.0.0.9")
    assert settings.hub_url == "http://studiohub-app:8090" and settings.app_credential == "shc_x"
    # Self-hosted, the hub's address; hosted, each account's own.
    assert settings.public_url("acme") == "https://studio.acme.test/bookings"
    assert settings.secret_path == tmp_path / "_apps" / "bookings" / "secret.key"


def test_manifest_and_health(app: TestClient) -> None:
    found = app.get("/_studio/manifest").json()
    assert found["slug"] == "bookings" and found["default_role"] == "user"
    assert [r["id"] for r in found["roles"]] == ["owner", "manager", "user"]
    assert "/book/" in found["public_paths"] and "/book" not in found["public_paths"]
    assert not any("/bookings".startswith(p) for p in found["public_paths"])
    assert app.get("/_studio/health").json()["status"] == "ok"
    assert app.get("/api/v1/health").status_code == 200  # Docker's check, from inside


def test_only_the_gateway_may_say_who_someone_is(behind: Settings) -> None:
    with TestClient(create_app(behind), client=("203.0.113.9", 4000)) as outsider:
        refused = outsider.get(f"{BASE}/auth/status", headers=person())
        assert refused.status_code == 403 and refused.json()["type"].endswith("not-through-gateway")
        assert outsider.get("/_studio/manifest").status_code == 200  # the hub's own calls


def test_the_hubs_calls_are_signed(app: TestClient) -> None:
    body = {"account_id": IDS["acme"]}
    assert app.post("/_studio/accounts/acme/provision", json=body).status_code == 401
    forged = {"Authorization": f"Bearer {token(key=Ed25519PrivateKey.generate())}"}
    assert app.post("/_studio/accounts/acme/provision", json=body, headers=forged).status_code == 401
    other_app = {"Authorization": f"Bearer {token(aud='ledger')}"}
    assert app.post("/_studio/accounts/acme/provision", json=body, headers=other_app).status_code == 401
    expired = {"Authorization": f"Bearer {token(exp_in=-60)}"}
    assert app.post("/_studio/accounts/acme/provision", json=body, headers=expired).status_code == 401
    made = app.post("/_studio/accounts/acme/provision", json=body, headers=signed())
    assert made.status_code == 200 and made.json()["provisioned"]


def test_provisioning_makes_the_accounts_folder(app: TestClient, behind: Settings) -> None:
    app.post("/_studio/accounts/acme/provision", json={"account_id": IDS["acme"]}, headers=signed())
    path = behind.database_path("acme")
    assert path == behind.data_dir / "acme" / "bookings" / "bookings.db" and path.exists()
    conn = connect(path)
    try:
        org = conn.execute("SELECT value FROM settings WHERE key = 'organisation'").fetchone()
        assert json.loads(org[0])["name"] == "acme"
    finally:
        conn.close()
    # When the hub sends the account's name, a new account takes it; one the owner named keeps theirs.
    app.post(
        "/_studio/accounts/acme/provision", json={"account_id": IDS["acme"], "name": "Acme Bakery"}, headers=signed()
    )
    assert app.get(f"{BASE}/public/page", headers=visitor()).json()["organisation"]["name"] == "Acme Bakery"
    app.put(f"{BASE}/organisation", json={"name": "Acme's"}, headers=person())
    app.post(
        "/_studio/accounts/acme/provision", json={"account_id": IDS["acme"], "name": "Acme Bakery"}, headers=signed()
    )
    assert app.get(f"{BASE}/public/page", headers=visitor()).json()["organisation"]["name"] == "Acme's"


def test_signed_in_through_the_gateway(app: TestClient) -> None:
    status = app.get(f"{BASE}/auth/status", headers=person()).json()
    assert status["hub"] and not status["setup_required"] and status["account"] == "acme"
    me = status["user"]
    assert me["csrf_token"] == CSRF  # the hub's, so its check and ours agree
    assert me["user"]["email"] == "ada@example.com" and me["user"]["name"] == "Ada Lovelace"
    assert me["user"]["role"] == "owner" and me["user"]["signs_in_with"] == "studio"
    # No cookie of ours ever reaches the browser.
    assert "set-cookie" not in {k.lower() for k in app.get(f"{BASE}/auth/status", headers=person()).headers}
    # Changes work with the hub's security token, and not without one.
    made = app.post(f"{BASE}/types", json=CONSULT, headers=person())
    assert made.status_code == 201, made.text
    no_token = {k: v for k, v in person().items() if k != "X-CSRF-Token"}
    assert app.post(f"{BASE}/types", json={**CONSULT, "slug": "x"}, headers=no_token).status_code == 403
    # The hub's role decides, every time.
    assert app.get(f"{BASE}/auth/me", headers=person(role="user")).json()["user"]["role"] == "user"


def test_nobody_signed_in_sees_only_public_pages(app: TestClient) -> None:
    assert app.get(f"{BASE}/bookings", headers=visitor()).status_code == 401
    assert app.get(f"{BASE}/auth/status", headers=visitor()).json()["user"] is None
    assert app.get(f"{BASE}/public/page", headers=visitor()).status_code == 200


def test_no_account_no_entry(app: TestClient) -> None:
    for headers in ({}, {"X-Studio-Account": "acme"}, {"X-Studio-Account": "../x", "X-Studio-Account-Id": IDS["acme"]}):
        found = app.get(f"{BASE}/public/page", headers=headers)
        assert found.status_code == 404 and found.json()["type"].endswith("no-account")


def test_accounts_are_separate(app: TestClient, behind: Settings) -> None:
    app.post(f"{BASE}/types", json=CONSULT, headers=person())
    zenith = person(account="zenith", user="usr_ben", email="ben@example.com")
    assert app.get(f"{BASE}/types", headers=zenith).json()["data"] == []
    assert len(app.get(f"{BASE}/types", headers=person()).json()["data"]) == 1
    assert behind.database_path("zenith").exists() and behind.database_path("acme") != behind.database_path("zenith")


def test_customers_book_with_nobody_signed_in(app: TestClient, behind: Settings) -> None:
    app.patch(f"{BASE}/me", json={"time_zone": "Australia/Perth"}, headers=person())
    app.post(f"{BASE}/types", json=CONSULT, headers=person())
    page = app.get(f"{BASE}/public/users/ada-lovelace", headers=visitor()).json()
    assert page["user"]["name"] == "Ada Lovelace"
    start = at(next_monday(), 10)
    body = {"start": start, "name": "Cara Customer", "email": "cara@example.com", "time_zone": "Europe/London",
            "answers": {"topic": "My chart", "first": "Yes"}}  # fmt: skip
    made = app.post(f"{BASE}/public/users/ada-lovelace/types/consultation/book", json=body, headers=visitor())
    assert made.status_code == 201, made.text
    manage = app.get(f"{BASE}/public/manage/{made.json()['token']}", headers=visitor())
    assert manage.status_code == 200
    # Links in emails point at the account's own address.
    assert behind.public_url("acme") == "https://acme.getstudioapps.test/bookings"


def test_the_hub_manages_logins_and_people(app: TestClient) -> None:
    for method, path in (
        ("POST", "/auth/setup"),
        ("POST", "/auth/login"),
        ("POST", "/auth/logout"),
        ("POST", "/auth/password"),
        ("POST", "/auth/two-factor/start"),
        ("PUT", "/auth/two-factor/requirement"),
        ("POST", "/auth/password-reset"),
        ("GET", "/auth/password-reset/abc"),
        ("POST", "/users"),
        ("PATCH", "/users/usr_x"),
        ("DELETE", "/users/usr_x"),
    ):
        found = app.request(method, f"{BASE}{path}", headers=person(), json={})
        assert found.status_code == 409, (method, path)
        assert found.json()["type"].endswith("managed-by-studiohub")
    renamed = app.patch(f"{BASE}/me", json={"name": "Someone Else"}, headers=person())
    assert renamed.status_code == 409
    kept = app.patch(f"{BASE}/me", json={"name": "Ada Lovelace", "slug": "ada"}, headers=person())
    assert kept.status_code == 200 and kept.json()["slug"] == "ada"
    assert app.get(f"{BASE}/users", headers=person()).status_code == 200  # the team, to look at


def test_the_hub_adds_changes_and_removes_people(app: TestClient, behind: Settings) -> None:
    app.post("/_studio/accounts/acme/provision", json={"account_id": IDS["acme"]}, headers=signed())
    doc = {"id": "usr_ben", "userName": "ben@example.com", "name": {"formatted": "Ben Baker"}, "role": "user"}
    assert app.put("/_studio/accounts/acme/users/usr_ben", json=doc, headers=signed()).status_code == 200
    team = {u["email"]: u for u in app.get(f"{BASE}/users", headers=person()).json()["data"]}
    assert team["ben@example.com"]["role"] == "user" and team["ben@example.com"]["active"]
    app.put("/_studio/accounts/acme/users/usr_ben", json={**doc, "role": "owner"}, headers=signed())
    team = {u["email"]: u for u in app.get(f"{BASE}/users", headers=person()).json()["data"]}
    assert team["ben@example.com"]["role"] == "owner"
    assert app.delete("/_studio/accounts/acme/users/usr_ben", headers=signed()).status_code == 204
    team = {u["email"]: u for u in app.get(f"{BASE}/users", headers=person()).json()["data"]}
    assert not team["ben@example.com"]["active"]  # their bookings still say whose they were
    # Given access again, they're back.
    app.put("/_studio/accounts/acme/users/usr_ben", json=doc, headers=signed())
    assert {u["email"]: u for u in app.get(f"{BASE}/users", headers=person()).json()["data"]}["ben@example.com"][
        "active"
    ]
    assert (
        app.post("/_studio/accounts/acme/sessions/revoke", json={"user_id": "usr_ben"}, headers=signed()).status_code
        == 204
    )


def test_sync_follows_the_hubs_list(app: TestClient) -> None:
    app.get(f"{BASE}/auth/status", headers=person())  # Ada arrives
    HUB_USERS["users"] = [
        {"id": "usr_ben", "userName": "ben@example.com", "name": {"formatted": "Ben Baker"}, "role": "user"}
    ]
    assert app.post("/_studio/accounts/acme/sync", headers=signed()).json() == {"users": 1}
    conn = connect(app.app.state.settings.database_path("acme"))  # type: ignore[attr-defined]
    try:
        rows = {r["email"]: r["active"] for r in conn.execute("SELECT email, active FROM users")}
    finally:
        conn.close()
    assert rows == {"ada@example.com": 0, "ben@example.com": 1}


def test_existing_logins_move_to_the_hub(app: TestClient, behind: Settings) -> None:
    """An install used on its own first: its password logins are listed (never their hashes)
    for the hub to import, then each one's password goes once they have a hub password."""
    app.post("/_studio/accounts/acme/provision", json={"account_id": IDS["acme"]}, headers=signed())
    conn = connect(behind.database_path("acme"))
    try:
        with transaction(conn):
            olive = people.create_user(conn, email="olive@example.com", name="Olive", password=PASSWORD, role="owner")
    finally:
        conn.close()
    listed = app.get("/_studio/accounts/acme/local-users", headers=signed()).json()["data"]
    assert listed == [{"id": olive, "email": "olive@example.com", "name": "Olive", "role": "owner"}]
    assert app.delete(f"/_studio/accounts/acme/local-users/{olive}", headers=signed()).status_code == 204
    assert app.get("/_studio/accounts/acme/local-users", headers=signed()).json()["data"] == []
    assert app.delete(f"/_studio/accounts/acme/local-users/{olive}", headers=signed()).status_code == 404
    # When they arrive from the hub with the same email, it's the same person.
    status = app.get(f"{BASE}/auth/status", headers=person(user="usr_olive", email="olive@example.com")).json()
    assert status["user"]["user"]["id"] == olive


def test_api_keys_work_through_the_gateway(app: TestClient) -> None:
    made = app.post(f"{BASE}/api-keys", json={"name": "Website"}, headers=person())
    assert made.status_code == 201, made.text
    key = {**visitor(), "Authorization": f"Bearer {made.json()['key']}"}
    assert app.get(f"{BASE}/bookings", headers=key).status_code == 200


def test_stats(app: TestClient) -> None:
    app.post("/_studio/accounts/acme/provision", json={"account_id": IDS["acme"]}, headers=signed())
    found = app.get("/_studio/accounts/acme/stats", headers=signed()).json()
    assert found == {"stats": {"bookings_today": 0, "bookings_week": 0, "waiting": 0}}


def asking(user: str, role: str) -> dict[str, str]:
    """The hub's signed call for one person, with their hub id and role in Bookings."""
    issued = int(time.time())
    claims = {"aud": "bookings", "sub": "studiohub", "user": user, "role": role, "iat": issued, "exp": issued + 120}
    parts = [
        _b64(json.dumps(p, separators=(",", ":")).encode())
        for p in ({"alg": "EdDSA", "typ": "JWT", "kid": KID}, claims)
    ]
    signing_input = ".".join(parts)
    return {"Authorization": f"Bearer {signing_input}.{_b64(KEY.sign(signing_input.encode()))}"}


def test_home_waiting_for_approval_and_activity(app: TestClient, behind: Settings) -> None:
    """Contract 2 (StudioHub's Home): bookings waiting for approval, an owner's being everyone's
    and a team member's their own, and each booking change told to the hub from the outbox."""
    import httpx

    from studioapps.bookings import integrations
    from studioapps.bookings.db import connect

    manifest = app.get("/_studio/manifest").json()
    assert manifest["contract"] == 2 and manifest["attention"] is True
    assert {e["type"] for e in manifest["events"]} >= {"booking.created", "booking.requested", "booking.cancelled"}
    assert [s["id"] for s in manifest["stats"]] == ["bookings_today", "bookings_week", "waiting"]
    app.patch(f"{BASE}/me", json={"time_zone": "Australia/Perth"}, headers=person())
    app.post(f"{BASE}/types", json={**CONSULT, "requires_approval": True}, headers=person())
    app.get(f"{BASE}/me", headers=person(account="acme", user="usr_ben", email="ben@example.com", role="user"))
    body = {
        "start": at(next_monday(), 10),
        "name": "Cara Customer",
        "email": "cara@example.com",
        "time_zone": "Australia/Perth",
        "answers": {"topic": "My chart"},
    }
    made = app.post(f"{BASE}/public/users/ada-lovelace/types/consultation/book", json=body, headers=visitor())
    assert made.status_code == 201, made.text

    path = "/_studio/accounts/acme/attention?user="
    owner = app.get(path + "usr_ada", headers=asking("usr_ada", "owner")).json()["items"]
    assert owner[0]["key"] == "waiting-for-approval" and owner[0]["count"] == 1
    assert owner[0]["link"].startswith("/bookings/bookings/")
    assert app.get(path + "usr_ben", headers=asking("usr_ben", "user")).json() == {"items": []}
    assert app.get(path + "usr_ada", headers=asking("usr_ben", "owner")).status_code == 400
    assert app.get("/_studio/accounts/acme/stats", headers=signed()).json()["stats"]["waiting"] == 1

    seen: list[dict[str, Any]] = []

    def hub(request: httpx.Request) -> httpx.Response:
        seen.append({"url": str(request.url), "auth": request.headers["authorization"], **json.loads(request.content)})
        return httpx.Response(204)

    conn = connect(behind.database_path("acme"))
    try:
        item = conn.execute("SELECT * FROM outbox WHERE kind = 'hub'").fetchone()
        assert item is not None and json.loads(item["payload"]) == {"event": "requested"}
        assert integrations.tell_hub(conn, behind, "acme", item, "requested", httpx.MockTransport(hub)) is True
    finally:
        conn.close()
    event = seen[0]
    assert event["url"] == "http://hub:8090/_hub/api/apps/bookings/events" and event["auth"] == "Bearer shc_secret"
    assert (
        event["type"] == "booking.requested" and event["account"] == "acme" and event["id"] == f"booking-{item['id']}"
    )
    assert event["data"]["customer"]["name"] == "Cara Customer" and "10:00 AM" in event["data"]["when"]
    assert event["link"] == f"/bookings/bookings/{event['data']['id']}"


def test_a_settled_session_writes_nothing(app: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """After the first request, the person and session are found by reading only, so busy
    accounts don't queue every page load behind SQLite's write lock."""
    app.get(f"{BASE}/auth/status", headers=person())
    writes: list[str] = []
    real = hub.transaction

    def counting(conn: Any) -> Any:
        writes.append("x")
        return real(conn)

    monkeypatch.setattr(hub, "transaction", counting)
    assert app.get(f"{BASE}/auth/status", headers=person()).json()["user"]["user"]["name"] == "Ada Lovelace"
    assert writes == []
    app.get(f"{BASE}/auth/status", headers=person(role="user"))  # a change is written
    assert writes == ["x"]


def test_pages_know_theyre_behind_the_hub(behind: Settings, tmp_path: Path) -> None:
    """Team pages load the hub's bar; customers' pages don't."""
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><html><head><title>T</title></head><body></body></html>")
    settings = Settings(**{**{f: getattr(behind, f) for f in behind.__slots__}, "web_dir": web})
    with TestClient(create_app(settings)) as client:
        team = client.get("/bookings/bookings", headers=person()).text
        assert "window.__HUB__=true" in team and '<script src="/_hub/bar.js" defer>' in team
        assert '<base href="/bookings/">' in team
        for path in ("/bookings/book/", "/bookings/book/ada/consultation", "/bookings/manage/abc"):
            page = client.get(path, headers=visitor()).text
            assert "window.__HUB__=true" in page and "/_hub/bar.js" not in page, path


def test_the_studio_network_is_never_called(behind: Settings) -> None:
    """Webhooks, calendars and Campaign can't be pointed at the hub, the shared Caddy or the
    other apps. On a hosted hub no private address is allowed; self-hosted, the office's are."""
    from studioapps.bookings import netguard
    from studioapps.bookings.errors import ProblemError

    self_hosted = Settings(
        **{**{f: getattr(behind, f) for f in behind.__slots__}, "base_url": "https://studio.acme.test"}
    )
    for settings in (behind, self_hosted):
        with pytest.raises(ProblemError):
            netguard.check(settings, "http://172.31.250.3:8090/_hub/api/apps")
    netguard.check(self_hosted, "https://192.168.1.10/remote.php/dav")  # an office Nextcloud
    with pytest.raises(ProblemError):
        netguard.check(behind, "https://192.168.1.10/remote.php/dav")  # hosted: {account} in the address


def test_no_stray_account_behind_the_hub(app: TestClient, behind: Settings) -> None:
    from studioapps.bookings import worker

    app.get(f"{BASE}/auth/status", headers=person())
    assert set(worker.run_once(behind)) == {"acme"}
    assert not (behind.data_dir / "main").exists()


def test_visitors_are_known_by_their_own_address(app: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Behind the gateway every request comes from it; the visitor's own address (for slowing
    down too many bookings) is the one the gateway forwards, and only the gateway's counts."""
    import studioapps.bookings.api.public as public

    seen: list[str] = []
    real = public._client

    def record(request: Any) -> str:
        seen.append(real(request))
        return seen[-1]

    monkeypatch.setattr(public, "_client", record)
    url = f"{BASE}/public/users/nobody/types/x/book"
    body = {"start": at(next_monday(), 10), "name": "Cara", "email": "cara@example.com", "time_zone": "UTC"}
    app.post(url, json=body, headers={**visitor(), "X-Forwarded-For": "198.51.100.7"})
    assert seen == ["198.51.100.7"]


def test_search_for_the_hubs_search_everywhere(app: TestClient, behind: Settings) -> None:
    """Contract 2 search (StudioHub design §7.4): bookings, services and customers; an owner finds
    everyone's, a team member their own, as on the bookings and customers screens."""
    app.patch(f"{BASE}/me", json={"time_zone": "Australia/Perth"}, headers=person())
    app.post(f"{BASE}/types", json=CONSULT, headers=person())
    app.get(f"{BASE}/me", headers=person(account="acme", user="usr_ben", email="ben@example.com", role="user"))
    body = {
        "start": at(next_monday(), 10),
        "name": "Cara Customer",
        "email": "cara@example.com",
        "time_zone": "Australia/Perth",
        "answers": {"topic": "My chart"},
    }
    assert (
        app.post(f"{BASE}/public/users/ada-lovelace/types/consultation/book", json=body, headers=visitor()).status_code
        == 201
    )

    path = "/_studio/accounts/acme/search?q="
    owner = app.get(path + "cara", headers=asking("usr_ada", "owner")).json()["results"]
    assert [r["type"] for r in owner] == ["booking", "customer"]
    assert owner[0]["title"] == "Consultation with Cara Customer" and "10:00 AM" in owner[0]["subtitle"]
    assert owner[0]["link"].startswith("/bookings/") and "confirmed" in owner[0]["subtitle"]
    assert owner[1] == {
        "type": "customer",
        "title": "Cara Customer",
        "subtitle": "cara@example.com",
        "link": owner[1]["link"],
    }
    services = app.get(path + "consult", headers=asking("usr_ada", "owner")).json()["results"]
    assert any(r["type"] == "service" and r["link"].startswith("/types/") for r in services)
    assert app.get(path + "cara", headers=asking("usr_ben", "user")).json() == {"results": []}  # not Ben's
    assert app.get(path + "cara", headers=asking("usr_nobody", "user")).json() == {"results": []}
    assert app.get(path + "cara&user=usr_ada", headers=asking("usr_ben", "owner")).status_code == 400
    listed = app.get(f"{BASE}/customers", params={"q": "cara"}, headers=person()).json()["data"]
    assert [c["name"] for c in listed] == ["Cara Customer"]  # the screen's own search agrees
    assert app.get("/_studio/manifest").json()["search"] is True


def test_my_bookings_behind_the_hub_use_the_hubs_customer_sign_in(app: TestClient) -> None:
    """StudioHub F10: /my/ is a customer path. The gateway says who the customer is; anyone else
    goes to the hub's customer sign-in. Bookings' own sign-in is off."""
    assert app.get("/_studio/manifest").json()["customer_paths"] == ["/my/"]
    away = app.get("/bookings/my/", headers=visitor(), follow_redirects=False)
    assert away.status_code == 303 and away.headers["location"].startswith("/_hub/customer/sign-in?next=")
    signed_in = {**visitor(), "X-Studio-Customer": "cus_1", "X-Studio-Customer-Email": "cara@example.com"}
    page = app.get("/bookings/my/", headers=signed_in)
    assert page.status_code == 200 and "Your bookings" in page.text and "Nothing booked yet" in page.text
    assert "/_hub/customer/sign-out" in page.text
    own = app.post(
        "/bookings/my/sign-in", data={"email": "cara@example.com"}, headers=visitor(), follow_redirects=False
    )
    assert own.status_code == 303  # sent to the hub's sign-in instead

    exported = app.get("/_studio/accounts/acme/customers/export", headers=signed())
    assert exported.status_code == 200 and exported.json() == {"format": "studioapps-customers/1", "customers": []}
    assert app.get("/_studio/accounts/acme/customers/export").status_code == 401
