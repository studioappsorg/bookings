"""
Bookings ·
server/studioapps/bookings/hub.py

Running behind StudioHub (STUDIO_HUB=on).

StudioHub signs people in, says which apps they may open and with what role, and sends every
request for Bookings through its gateway (the shared Caddy) at STUDIO_BASE_PATH, e.g.
/bookings. The gateway adds X-Studio-* headers saying which account and person a request is
for. Here Bookings:

- believes those headers only from the gateway (STUDIO_GATEWAY_IPS);
- keeps each hub account's bookings in the hub's account folder,
  `<hub data>/<account>/bookings/bookings.db`, made the first time it's needed;
- knows people by the hub's id, adding anyone it hasn't met yet as they arrive, with the hub's
  role for them: Owner; Manager (runs everyone's bookings, classes and customers, but not the
  settings or the team); or Team member (who has a booking page and their own calendar, and sees
  the rest of the team's unless the owner turns that off);
- gives each person one Bookings session per account, kept by the server and never sent to
  the browser, so the rest of the app (the security token included) works as it does alone;
- leaves logging in, two-factor login, passwords and adding or removing people to the hub;
- lets customers' pages through without anyone signed in: the hub's gateway reads them from
  the manifest's `public_paths`, and sends only the account;
- answers the hub's own calls at /_studio/..., which the gateway never lets a browser reach,
  checking the hub's signed token (EdDSA, keys from the hub's /.well-known/jwks.json).

Without STUDIO_HUB nothing here is used, and Bookings runs exactly as before.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import contextvars
import hashlib
import hmac
import logging
import re
import secrets
import sqlite3
import threading
from collections.abc import Awaitable, Callable, MutableMapping
from datetime import UTC, datetime, timedelta
from http.cookies import SimpleCookie
from typing import Annotated, Any
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, Header, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from studioapps.hub import HubKeys, get_json, studio_path
from studioapps.hub import report_started as _report_started

from . import __version__, audit, people, store, tenancy
from .automation import BOOKING_EXAMPLE, MANIFEST_ACTIONS
from .config import APP_FOLDER, Settings
from .db import connect, transaction
from .errors import ProblemError, problems
from .home import STATS as HOME_STATS
from .hubanswers import ANSWERS
from .twofactor import TRUST_COOKIE

log = logging.getLogger("bookings")

SLUG = APP_FOLDER
"""The app's name in the hub: its path, its folder in each account, and its tokens' audience."""

ROLES = [
    {"id": "owner", "name": "Owner"},
    {"id": "manager", "name": "Manager"},
    {"id": "user", "name": "Team member"},
]

MANIFEST: dict[str, Any] = {
    "slug": SLUG,
    "name": "Bookings",
    "version": __version__,
    "contract": 2,
    "roles": ROLES,
    "default_role": "user",
    "port": 8080,
    # What customers open without signing in: booking pages, the private link to move or cancel
    # a booking, the script websites embed, the files those pages load, their API, and calendar
    # feeds (whose address is the key). "/book/" keeps its slash so "/bookings" isn't public.
    "public_paths": [
        "/book/",
        "/manage/",
        "/embed.js",
        "/app.js",
        "/styles.css",
        "/api/v1/public/",
        "/api/v1/feeds/",
    ],
    # Scripts may call the API with one of the account's API keys.
    "api_paths": ["/api/v1/"],
    # Customers signed in to the hub's customer sign-in (StudioHub F10): their bookings.
    "customer_paths": ["/my/"],
    # Contract 2: StudioHub's Home (design §7): figures, things needing attention, activity.
    # It loads the Demo module's sample business (demo.py).
    "demo": {"format": 1},
    "stats": [{**s, "link": f"/{SLUG}{s['link']}"} for s in HOME_STATS],
    "attention": True,
    "search": True,
    "events": [
        {
            "type": "booking.created",
            "summary": "{customer.name} booked {title} for {when}",
            "feed": True,
            "example": BOOKING_EXAMPLE,
        },
        {"type": "booking.requested", "summary": "{customer.name} asked to book {title} for {when}", "feed": True},
        {"type": "booking.approved", "summary": "{title} with {customer.name} on {when} approved", "feed": True},
        {"type": "booking.rescheduled", "summary": "{title} with {customer.name} moved to {when}", "feed": True},
        {
            "type": "booking.cancelled",
            "summary": "{title} with {customer.name} on {when} cancelled",
            "feed": True,
            "example": {**BOOKING_EXAMPLE, "status": "cancelled", "cancel_reason": "Can't make it"},
        },
    ],
    # Contract 2: what StudioHub's automations can ask Bookings to do (automation.py).
    "actions": MANIFEST_ACTIONS,
    # What Members may ask it straight away, through the hub, for booking in the member area
    # (hubanswers.py).
    "answers": ANSWERS,
}

HUB_ACCOUNT: contextvars.ContextVar[str | None] = contextvars.ContextVar("hub_account", default=None)
"""The account the gateway named for this request (its username, which is its folder)."""

ACCOUNT_ID = re.compile(r"^acc_[A-Za-z0-9]{1,36}$")
SESSION_KEY = "hub_session_key"
HUB_ACCOUNT_ID = "hub_account_id"

ASGIApp = Callable[[MutableMapping[str, Any], Any, Any], Awaitable[None]]


def _role(value: str) -> str:
    return value if value in people.ROLES else "user"


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Accounts: the hub's, each with its folder


_ready: set[tuple[str, str]] = set()
"""(data folder, account) pairs set up in this process."""
_ready_lock = threading.Lock()


def ensure_account(settings: Settings, account: str, account_id: str = "", name: str = "") -> None:
    """The hub's account, with its database made and migrated, and the hub's id for it noted.
    A new account is named as the hub names it (or by its username) until the owner changes it."""
    done = (str(settings.data_dir), account)
    if done in _ready and not name:
        return
    if not tenancy.valid_name(account):
        raise ProblemError(404, "no-account", "No such account")
    with _ready_lock:
        if done in _ready and not name:
            return
        conn = connect(tenancy.create(settings, account))
        try:
            with transaction(conn):
                if account_id and store.get(conn, HUB_ACCOUNT_ID) != account_id:
                    store.put(conn, HUB_ACCOUNT_ID, account_id)
                org = store.get(conn, "organisation")
                if not org or (name and org.get("name") == account):
                    store.put(conn, "organisation", {**store.organisation(conn), "name": name or account})
        finally:
            conn.close()
        _ready.add(done)


def _open(settings: Settings, account: str) -> sqlite3.Connection:
    ensure_account(settings, account)
    return connect(settings.database_path(account))


# ---------------------------------------------------------------------------
# People


def upsert_user(conn: sqlite3.Connection, hub_id: str, email: str, name: str, role: str) -> str:
    """Call inside a transaction. The person's row, made or brought up to date, and switched on.
    Someone who already logs in here with the same email is linked to the hub's id."""
    email = email.strip().lower()
    row = conn.execute("SELECT * FROM users WHERE hub_user_id = ?", (hub_id,)).fetchone()
    if row is None:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if row is None:
        org = store.organisation(conn)
        user_id = people.create_user(
            conn, email=email, name=name, password=None, role=role, time_zone=org["time_zone"],
            signs_in_with="studio",
        )  # fmt: skip
        conn.execute("UPDATE users SET hub_user_id = ? WHERE id = ?", (hub_id, user_id))
        audit.record(conn, user_id, "user.added", user_id, via="studiohub", role=role)
        return user_id
    user_id = str(row["id"])
    wanted = (hub_id, email, name or row["name"], role, 1)
    had = people.role_of(row)
    if (row["hub_user_id"], row["email"], row["name"], had, row["active"]) != wanted:
        clash = conn.execute("SELECT 1 FROM users WHERE email = ? AND id != ?", (email, user_id)).fetchone()
        conn.execute(
            "UPDATE users SET hub_user_id = ?, email = ?, name = ?, active = 1 WHERE id = ?",
            (hub_id, row["email"] if clash else email, wanted[2], user_id),
        )
        people.set_role(conn, user_id, role)
        if had != role or not row["active"]:
            audit.record(conn, user_id, "user.changed", user_id, via="studiohub", role=role)
    return user_id


def switch_off(conn: sqlite3.Connection, user_id: str) -> None:
    """Call inside a transaction. They can't open Bookings or be booked; their bookings stay."""
    conn.execute("UPDATE users SET active = 0 WHERE id = ?", (user_id,))
    conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    audit.record(conn, user_id, "user.changed", user_id, via="studiohub", active=False)


def _secret(conn: sqlite3.Connection) -> bytes:
    """This account's key for the server-side sessions (made once)."""
    found = store.get(conn, SESSION_KEY)
    if not found:
        found = secrets.token_hex(32)
        store.put(conn, SESSION_KEY, found)
    return bytes.fromhex(found)


def _settled_token(
    conn: sqlite3.Connection, account: str, hub_id: str, who: tuple[str, str, str], csrf: str
) -> str | None:
    """The session's cookie value if the person and their session are already as the gateway
    says (and the session isn't near its end), found without writing anything."""
    found = store.get(conn, SESSION_KEY)
    if not found:
        return None
    row = conn.execute(
        "SELECT email, name, role, manages, active FROM users WHERE hub_user_id = ?", (hub_id,)
    ).fetchone()
    email, name, role = who
    if (
        row is None
        or (row["email"], people.role_of(row), row["active"]) != (email, role, 1)
        or (name and row["name"] != name)
    ):
        return None
    token = "hub." + hmac.new(bytes.fromhex(found), f"{account}:{hub_id}".encode(), hashlib.sha256).hexdigest()
    session = conn.execute(
        "SELECT csrf_token, expires_at FROM sessions WHERE token_hash = ?", (people.token_hash(token),)
    ).fetchone()
    if session is None or session["csrf_token"] != csrf:
        return None
    if datetime.fromisoformat(session["expires_at"]) < datetime.now(UTC) + timedelta(days=1):
        return None
    return token


def session_for(settings: Settings, account: str, headers: dict[str, str]) -> str | None:
    """The Bookings session for the person the gateway names: their row and session made or
    brought up to date. Returns the session's cookie value (which only ever travels inside the
    server), or None when nobody is signed in."""
    hub_id = headers.get("x-studio-user", "")
    if not hub_id:
        return None
    email = headers.get("x-studio-email", "").strip().lower()
    name = unquote(headers.get("x-studio-name", ""))
    role = _role(headers.get("x-studio-role", "user"))
    csrf = headers.get("x-studio-csrf", "") or secrets.token_urlsafe(24)
    conn = _open(settings, account)
    try:
        settled = _settled_token(conn, account, hub_id, (email, name, role), csrf)
        if settled:
            return settled  # the usual case: nothing to write, so no write lock
        with transaction(conn):
            user_id = upsert_user(conn, hub_id, email, name, role)
            mac = hmac.new(_secret(conn), f"{account}:{hub_id}".encode(), hashlib.sha256)
            token = "hub." + mac.hexdigest()
            hashed = people.token_hash(token)
            moment = datetime.now(UTC)
            row = conn.execute("SELECT csrf_token, expires_at FROM sessions WHERE token_hash = ?", (hashed,)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO sessions (token_hash, user_id, csrf_token, created_at, expires_at, last_seen_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (hashed, user_id, csrf, _iso(moment), _iso(moment + people.SESSION_LIFETIME), _iso(moment)),
                )
                conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (_iso(moment), user_id))
            elif row["csrf_token"] != csrf or datetime.fromisoformat(row["expires_at"]) < moment + timedelta(days=1):
                conn.execute(
                    "UPDATE sessions SET csrf_token = ?, expires_at = ? WHERE token_hash = ?",
                    (csrf, _iso(moment + people.SESSION_LIFETIME), hashed),
                )
    finally:
        conn.close()
    return token


# ---------------------------------------------------------------------------
# The gateway: only it may say who someone is


# What the hub does instead: logging in and out, two-factor login, passwords and resetting them,
# and adding, changing or removing people.
_HUB_DOES = [
    (
        frozenset({"POST", "PUT", "DELETE"}),
        re.compile(
            r"^/api/v1/auth/(setup|login|login/code|login/resend|logout|password|two-factor/.+|password-reset.*)$"
        ),
    ),
    (frozenset({"GET"}), re.compile(r"^/api/v1/auth/password-reset/.+$")),
    (frozenset({"POST", "PATCH", "PUT", "DELETE"}), re.compile(r"^/api/v1/users(/.*)?$")),
]


def hub_does(method: str, path: str) -> bool:
    return any(method in methods and pattern.match(path) for methods, pattern in _HUB_DOES)


def _strip_sign_in_cookies(raw: str) -> str:
    """The browser's cookies without Bookings' own sign-in ones (the hub signs people in)."""
    jar: SimpleCookie = SimpleCookie()
    try:
        jar.load(raw)
    except Exception:
        return ""
    ours = (people.SESSION_COOKIE, TRUST_COOKIE)
    return "; ".join(f"{k}={m.coded_value}" for k, m in jar.items() if k not in ours)


class HubScope:
    """Inside the base path (it sits inside BasePath, so paths here are the app's own): every
    request is for the account the gateway names, as the person it names, if any."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings

    async def __call__(self, scope: MutableMapping[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path: str = scope.get("path", "")
        if studio_path(path) or path == "/api/v1/health":
            return await self.app(scope, receive, send)
        if hub_does(scope.get("method", "GET"), path):
            await problems.send(
                send, 409, "managed-by-studiohub", "Managed in StudioHub",
                "Signing in, passwords and people are looked after in StudioHub.",
            )  # fmt: skip
            return None
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        account = headers.get("x-studio-account", "")
        account_id = headers.get("x-studio-account-id", "")
        if not tenancy.valid_name(account) or not ACCOUNT_ID.match(account_id):
            await problems.send(send, 404, "no-account", "No account", "Open Bookings from StudioHub.")
            return None
        await run_in_threadpool(ensure_account, self.settings, account, account_id)
        token = None
        if not headers.get("authorization"):
            token = await run_in_threadpool(session_for, self.settings, account, headers)
        cookies = _strip_sign_in_cookies(headers.get("cookie", ""))
        if token:
            ours = f"{people.SESSION_COOKIE}={token}"
            cookies = f"{cookies}; {ours}" if cookies else ours
        raw = [(k, v) for k, v in scope.get("headers", []) if k.lower() != b"cookie"]
        if cookies:
            raw.append((b"cookie", cookies.encode("latin-1")))
        reset = HUB_ACCOUNT.set(account)
        try:
            await self.app(dict(scope, headers=raw), receive, send)
        finally:
            HUB_ACCOUNT.reset(reset)
        return None


# ---------------------------------------------------------------------------
# The hub's signed calls


def _get_json(url: str, credential: str = "") -> dict[str, Any]:
    return get_json(url, credential)


def hub_keys(settings: Settings) -> HubKeys:
    return HubKeys(settings.hub_url, SLUG, lambda url: _get_json(url))


def report_started(settings: Settings) -> None:
    _report_started(SLUG, __version__, settings.hub_url, settings.app_credential)


class UserDocument(BaseModel):
    """What the hub sends for a person (SCIM-style names)."""

    model_config = ConfigDict(extra="ignore")
    id: Annotated[str, Field(min_length=1, max_length=100)]
    userName: Annotated[str, Field(min_length=3, max_length=320)]  # SCIM's name for it
    name: dict[str, str] = Field(default_factory=dict)
    active: bool = True
    role: str = "user"


class Provision(BaseModel):
    model_config = ConfigDict(extra="ignore")
    account_id: Annotated[str, Field(min_length=5, max_length=40)]
    name: Annotated[str, Field(max_length=200)] = ""
    """The account's display name, when the hub sends it ("Acme Clinic" for acme-clinic)."""


class Revoke(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str = ""


def studio_router(settings: Settings, keys: HubKeys) -> APIRouter:
    """/_studio/...: called by the hub on the internal network, never through the gateway."""
    router = APIRouter(prefix="/_studio", include_in_schema=False)

    def hub_call(authorization: Annotated[str | None, Header()] = None) -> dict[str, Any]:
        token = (authorization or "").removeprefix("Bearer ").strip()
        if not token:
            raise ProblemError(401, "bad-token", "StudioHub's signed token is missing")
        return keys.verify(token)

    signed = [Depends(hub_call)]

    @router.get("/manifest")
    def manifest() -> dict[str, Any]:
        return MANIFEST

    @router.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__}

    @router.post("/accounts/{account}/provision", dependencies=signed)
    def provision(account: str, body: Provision) -> dict[str, Any]:
        if not ACCOUNT_ID.match(body.account_id):
            raise ProblemError(422, "bad-account", "Not an account id")
        ensure_account(settings, account, body.account_id, body.name.strip())
        return {"account": account, "provisioned": True}

    @router.post("/accounts/{account}/deprovision", status_code=204, dependencies=signed)
    def deprovision(account: str) -> Response:
        # The hub stops sending anyone; the bookings stay until the account is deleted.
        return Response(status_code=204)

    @router.put("/accounts/{account}/users/{user_id}", dependencies=signed)
    def put_user(account: str, user_id: str, body: UserDocument) -> dict[str, Any]:
        conn = _open(settings, account)
        try:
            with transaction(conn):
                local_id = upsert_user(conn, user_id, body.userName, body.name.get("formatted", ""), _role(body.role))
                if not body.active:
                    switch_off(conn, local_id)
        finally:
            conn.close()
        return {"id": local_id}

    @router.delete("/accounts/{account}/users/{user_id}", status_code=204, dependencies=signed)
    def delete_user(account: str, user_id: str) -> Response:
        """They no longer have Bookings: switched off, so their bookings still say whose they are."""
        conn = _open(settings, account)
        try:
            with transaction(conn):
                row = conn.execute("SELECT id, active FROM users WHERE hub_user_id = ?", (user_id,)).fetchone()
                if row is not None and row["active"]:
                    switch_off(conn, row["id"])
        finally:
            conn.close()
        return Response(status_code=204)

    @router.post("/accounts/{account}/sessions/revoke", status_code=204, dependencies=signed)
    def revoke(account: str, body: Revoke | None = None) -> Response:
        # The gateway checks every request with the hub, so nothing here outlives a sign-out;
        # this just drops the server-side session, which the next request makes again.
        if body and body.user_id:
            conn = _open(settings, account)
            try:
                with transaction(conn):
                    conn.execute(
                        "DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE hub_user_id = ?)",
                        (body.user_id,),
                    )
            finally:
                conn.close()
        return Response(status_code=204)

    # The Demo module's sample business (demo.py; StudioHub README "Demo accounts").

    @router.get("/accounts/{account}/demo", dependencies=signed)
    def demo_status(account: str) -> dict[str, Any]:
        from . import demo

        conn = _open(settings, account)
        try:
            return {"empty": demo.is_empty(conn), "format": demo.FORMAT}
        finally:
            conn.close()

    @router.post("/accounts/{account}/demo/load", dependencies=signed)
    def demo_load(account: str, body: dict[str, Any]) -> dict[str, Any]:
        """Writes the account's sample records in one go. Without `replace` the account must be empty."""
        from . import demo

        hub_ids = {str(k): str(v) for k, v in (body.get("people") or {}).items()}
        conn = _open(settings, account)
        try:
            with transaction(conn):
                if body.get("replace"):
                    demo.clear(conn)
                elif not demo.is_empty(conn):
                    raise ProblemError(409, "not-empty", "This account already has bookings", None)
                try:
                    return demo.load(conn, body, hub_ids)
                except (demo.DemoError, KeyError, TypeError, ValueError, sqlite3.IntegrityError) as exc:
                    raise ProblemError(422, "bad-demo", "The sample data isn't valid", str(exc)) from exc
        finally:
            conn.close()

    @router.post("/accounts/{account}/sync", dependencies=signed)
    def sync(account: str) -> dict[str, Any]:
        """Bring the account's people in line with the hub's list."""
        if not settings.hub_url or not settings.app_credential:
            raise ProblemError(409, "no-hub", "STUDIO_HUB_URL and STUDIO_APP_CREDENTIAL aren't set")
        listed = _get_json(
            f"{settings.hub_url}/_hub/api/apps/{SLUG}/accounts/{quote(account)}/users", settings.app_credential
        )
        found = [UserDocument.model_validate(u) for u in listed.get("users", [])]
        conn = _open(settings, account)
        try:
            with transaction(conn):
                keep = {
                    upsert_user(conn, p.id, p.userName, p.name.get("formatted", ""), _role(p.role))
                    for p in found
                    if p.active
                }
                for row in conn.execute("SELECT id FROM users WHERE hub_user_id IS NOT NULL AND active = 1").fetchall():
                    if row["id"] not in keep:
                        switch_off(conn, row["id"])
        finally:
            conn.close()
        return {"users": len(keep)}

    @router.get("/accounts/{account}/customers/export", dependencies=signed)
    def customers_export(account: str) -> dict[str, Any]:
        """The customers who signed in to Bookings on its own, with their password hashes, for
        the hub to take over when Bookings joins it (StudioHub F10, studioapps.customers' format)."""
        from studioapps import customers

        from .customer_area import open_store, signin_path

        if not tenancy.valid_name(account) or not signin_path(settings, account).exists():
            return {"format": customers.EXPORT_FORMAT, "customers": []}
        conn = open_store(settings, account)
        try:
            return customers.export_customers(conn)
        finally:
            conn.close()

    @router.get("/accounts/{account}/stats", dependencies=signed)
    def stats(account: str) -> dict[str, Any]:
        """Figures for StudioHub's Home."""
        from . import home

        conn = _open(settings, account)
        try:
            return {"stats": home.stats(conn)}
        finally:
            conn.close()

    @router.get("/accounts/{account}/search")
    def search(
        account: str,
        q: str = "",
        user: str = "",
        limit: int = 8,
        claims: dict[str, Any] = Depends(hub_call),  # noqa: B008  (a closure: Annotated can't name it)
    ) -> dict[str, Any]:
        """StudioHub's search everywhere: an owner finds everyone's, a team member their own."""
        from . import search as finding

        hub_id = str(claims.get("user") or "")
        if not hub_id or (user and user != hub_id):
            raise ProblemError(400, "no-user", "Whose search?", "The token names no person.")
        conn = _open(settings, account)
        try:
            owner = claims.get("role") == "owner"
            row = conn.execute("SELECT id FROM users WHERE hub_user_id = ? AND active = 1", (hub_id,)).fetchone()
            if row is None and not owner:
                return {"results": []}
            mine = None if owner else row["id"]
            return {"results": finding.find(conn, q[:100], mine, max(1, min(limit, 20)))}
        finally:
            conn.close()

    @router.get("/accounts/{account}/attention")
    def attention(
        account: str,
        user: str = "",
        claims: dict[str, Any] = Depends(hub_call),  # noqa: B008  (a closure: Annotated can't name it)
    ) -> dict[str, Any]:
        """Bookings waiting for this person's approval. The token says who's asking and their role."""
        from . import home

        hub_id = str(claims.get("user") or "")
        if not hub_id or (user and user != hub_id):
            raise ProblemError(400, "no-user", "Whose attention?", "The token names no person.")
        conn = _open(settings, account)
        try:
            row = conn.execute("SELECT id FROM users WHERE hub_user_id = ? AND active = 1", (hub_id,)).fetchone()
            role = "owner" if claims.get("role") == "owner" else "user"
            items = home.attention(conn, row["id"] if row else None, role, settings.base_path)
        finally:
            conn.close()
        return {"items": items}

    @router.post("/accounts/{account}/actions/{action}")
    def do_action(
        account: str,
        action: str,
        body: dict[str, Any],
        idempotency_key: Annotated[str, Header()] = "",
        claims: dict[str, Any] = Depends(hub_call),  # noqa: B008  (a closure: Annotated can't name it)
    ) -> dict[str, Any]:
        """An automation step (design §6.2): automation.py, once per Idempotency-Key."""
        from . import hubactions
        from .automation import ACTIONS

        do = ACTIONS.get(action)
        if do is None:
            raise ProblemError(404, "no-action", f"Bookings has no action {action!r}")
        conn = _open(settings, account)
        reset = HUB_ACCOUNT.set(account)
        try:
            return hubactions.perform(conn, idempotency_key, action, body, do, claims)
        finally:
            HUB_ACCOUNT.reset(reset)
            conn.close()

    @router.post("/accounts/{account}/answers/{question}")
    def answer(
        account: str,
        question: str,
        body: dict[str, Any],
        claims: dict[str, Any] = Depends(hub_call),  # noqa: B008  (a closure: Annotated can't name it)
    ) -> dict[str, Any]:
        """Another app asking, through the hub (hubanswers.py). `from` names it."""
        from . import hubanswers

        conn = _open(settings, account)
        reset = HUB_ACCOUNT.set(account)
        try:
            return hubanswers.answer(conn, question, body, str(claims.get("from") or ""))
        finally:
            HUB_ACCOUNT.reset(reset)
            conn.close()

    @router.get("/accounts/{account}/local-users", dependencies=signed)
    def local_users(account: str) -> dict[str, Any]:
        """The account's people who log in with a Bookings password, for the hub to move
        over. Never their password hashes."""
        conn = _open(settings, account)
        try:
            rows = conn.execute(
                "SELECT id, email, name, role FROM users"
                " WHERE active = 1 AND signs_in_with = 'password' AND password_hash != ? ORDER BY created_at",
                (people.NO_LOCAL_PASSWORD,),
            ).fetchall()
        finally:
            conn.close()
        return {"data": [{"id": r["id"], "email": r["email"], "name": r["name"], "role": r["role"]} for r in rows]}

    @router.delete("/accounts/{account}/local-users/{local_id}", status_code=204, dependencies=signed)
    def delete_local(account: str, local_id: str) -> Response:
        """They've chosen a StudioHub password: their Bookings login goes, their row stays."""
        conn = _open(settings, account)
        try:
            with transaction(conn):
                changed = conn.execute(
                    "UPDATE users SET password_hash = ?, signs_in_with = 'studio', two_factor = 0"
                    " WHERE id = ? AND signs_in_with = 'password'",
                    (people.NO_LOCAL_PASSWORD, local_id),
                ).rowcount
                if changed:
                    conn.execute("DELETE FROM sessions WHERE user_id = ?", (local_id,))
                    conn.execute("DELETE FROM trusted_devices WHERE user_id = ?", (local_id,))
                    audit.record(conn, local_id, "user.changed", local_id, via="studiohub", password=False)
        finally:
            conn.close()
        return Response(status_code=204 if changed else 404)

    return router
