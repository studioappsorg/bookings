"""My bookings: customers sign in to see their bookings (StudioHub F10, design §12.2).

Bookings keeps its customers for the team (`customers`, with their bookings). Signing in is
studioapps.customers' job, and where it runs depends on the install:

- **Standalone,** Bookings runs it, in its own file beside the account's database
  (`customer-sign-in.db`, so its tables never meet the team's `customers`). The customer signs in
  at `/my/` with a password, or a link by email (which also makes their sign-in the first time).
- **Behind StudioHub,** the hub runs it for the account: `/my/` is one of Bookings'
  `customer_paths`, the gateway says who the customer is (`X-Studio-Customer-Email`), and anyone
  else is sent to the hub's customer sign-in. Bookings' own is off.

Either way, a customer's bookings are those made with their email. Each links to its private
page to move or cancel it. Joining a hub, the hub takes these customers, with their passwords,
from `GET /_studio/accounts/{account}/customers/export` (hub.py).
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from studioapps.customers import pages

from studioapps import customers

from . import mail, store
from .config import Settings
from .db import connect, parse_utc
from .deps import Account, Db

router = APIRouter(prefix="/my", tags=["My bookings"])

COOKIE = "bk_customer"
"""Bookings' own customer cookie, standalone. Behind StudioHub the hub's is used instead."""


def signin_path(settings: Settings, account: str) -> Path:
    return settings.database_path(account).with_name("customer-sign-in.db")


def open_store(settings: Settings, account: str) -> sqlite3.Connection:
    conn = connect(signin_path(settings, account))
    customers.ensure_schema(conn)
    return conn


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _brand(conn: sqlite3.Connection) -> pages.Brand:
    org = store.organisation(conn)
    return pages.Brand(org["name"] or "Bookings", org["accent"] or "#1f3a5f", org["logo_url"] or "")


def _html(text: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(text, status_code=status, headers={"Cache-Control": "no-store"})


def _who(request: Request, settings: Settings, account: str) -> tuple[str, str] | None:
    """(email, name) of the signed-in customer, or None."""
    if settings.hub:
        email = request.headers.get("x-studio-customer-email", "")
        return (email, request.headers.get("x-studio-customer-name", "")) if email else None
    token = request.cookies.get(COOKIE, "")
    if not token:
        return None
    signin = open_store(settings, account)
    try:
        session = customers.load_session(signin, token, "")
    finally:
        signin.close()
    return (session.customer.email, session.customer.name) if session else None


def _when(value: str, zone: str) -> str:
    moment = parse_utc(value)
    try:
        from zoneinfo import ZoneInfo

        moment = moment.astimezone(ZoneInfo(zone)) if zone else moment
    except (KeyError, ValueError):
        pass
    return moment.strftime("%a %d %b %Y, %I:%M %p").replace(" 0", " ")


def _list(conn: sqlite3.Connection, settings: Settings, account: str, email: str, name: str) -> str:
    base = settings.public_url(account)
    rows = conn.execute(
        "SELECT b.title, b.start_utc, b.status, b.manage_token, c.time_zone FROM bookings b"
        " JOIN customers c ON c.id = b.customer_id WHERE lower(c.email) = ?"
        " ORDER BY b.start_utc DESC LIMIT 200",
        (email.lower(),),
    ).fetchall()
    now = datetime.now(UTC)
    coming = [r for r in rows if parse_utc(r["start_utc"]) >= now and r["status"] in ("pending", "confirmed")]
    coming.reverse()
    past = [r for r in rows if r not in coming]

    def item(r: sqlite3.Row, manage: bool) -> str:
        link = f' · <a href="{escape(base)}/manage/{escape(r["manage_token"])}">Move or cancel</a>' if manage else ""
        state = "" if r["status"] == "confirmed" else f" ({escape(r['status'].replace('_', ' '))})"
        when = escape(_when(r["start_utc"], r["time_zone"]))
        return f"<li><strong>{escape(r['title'])}</strong><br>{when}{state}{link}</li>"

    upcoming = "".join(item(r, True) for r in coming) or "<li>Nothing booked yet.</li>"
    earlier = "".join(item(r, False) for r in past[:20])
    out_to = "/_hub/customer/sign-out" if settings.hub else f"{escape(settings.base_path)}/my/sign-out"
    sign_out = f'<form method="post" action="{out_to}"><button class="plain">Sign out</button></form>'
    body = (
        f'<h1>Your bookings</h1><p class="muted">{escape(name or email)}</p>'
        f"<h2>Coming up</h2><ul>{upcoming}</ul>"
        + (f"<h2>Earlier</h2><ul>{earlier}</ul>" if earlier else "")
        + f'<p><a href="{escape(base)}/book/">Book something</a></p>'
        + (
            ""
            if settings.hub
            else f'<form method="post" action="{escape(settings.base_path)}/my/password">'
            '<label for="password">Choose a password, to sign in without a link</label>'
            '<input id="password" name="password" type="password" autocomplete="new-password" minlength="10" required>'
            '<button class="plain">Save it</button></form>'
        )
        + sign_out
    )
    return pages._page(_brand(conn), "Your bookings", body)


@router.get("/", response_class=HTMLResponse, summary="Your bookings, once signed in")
def my_bookings(request: Request, account: Account, conn: Db) -> Response:
    settings = _settings(request)
    who = _who(request, settings, account)
    if who is None:
        if settings.hub:
            return RedirectResponse(f"/_hub/customer/sign-in?next={quote(settings.base_path + '/my/')}", 303)
        return _html(pages.sign_in(_brand(conn), action=f"{settings.base_path}/my/sign-in"))
    return _html(_list(conn, settings, account, *who))


@router.post("/sign-in", summary="Sign in with a password, or get a link by email (standalone)")
def sign_in(
    request: Request,
    account: Account,
    conn: Db,
    email: Annotated[str, Form(max_length=320)],
    password: Annotated[str, Form(max_length=200)] = "",
) -> Response:
    settings = _settings(request)
    if settings.hub:
        return RedirectResponse("/_hub/customer/sign-in", 303)
    brand = _brand(conn)
    action = f"{settings.base_path}/my/sign-in"
    signin = open_store(settings, account)
    try:
        if password:
            who = customers.authenticate(signin, "", email, password)
            if who is None:
                wrong = "Wrong email or password. Leave the password blank to get a link by email."
                return _html(pages.sign_in(brand, action=action, email=email, error=wrong), 401)
            with signin:
                token = customers.start_session(signin, who.id, request.headers.get("user-agent", ""))
            response = RedirectResponse(f"{settings.base_path}/my/", 303)
            _cookie(response, settings, token)
            return response
        try:
            with signin:
                token = customers.new_link(signin, "", email, next_path=f"{settings.base_path}/my/")
        except customers.CustomerProblem as exc:
            return _html(pages.sign_in(brand, action=action, email=email, error=str(exc)), 422)
    finally:
        signin.close()
    link = f"{settings.public_url(account)}/my/link/{token}"
    mail.send(
        conn, settings, email.strip(), f"Sign in to {brand.business}",
        f"Here's your link to see your bookings with {brand.business}:\n\n{link}\n\n"
        "It works once, for 30 minutes. If you didn't ask for it, you can ignore this email.\n",
        account=account,
    )  # fmt: skip
    return _html(pages.sign_in(brand, action=action, email=email, sent=True))


@router.get("/link/{token}", summary="A customer's sign-in link (standalone)")
def use_link(token: str, request: Request, account: Account, conn: Db) -> Response:
    settings = _settings(request)
    signin = open_store(settings, account)
    try:
        with signin:
            who, _ = customers.use_link(signin, "", token)
            session = customers.start_session(signin, who.id, request.headers.get("user-agent", ""))
    except customers.CustomerProblem as exc:
        return _html(pages.message(_brand(conn), "That link doesn't work", str(exc)), 410)
    finally:
        signin.close()
    response = RedirectResponse(f"{settings.base_path}/my/", 303)
    _cookie(response, settings, session)
    return response


@router.post("/password", summary="Choose a password, to sign in without a link next time (standalone)")
def choose_password(
    request: Request, account: Account, conn: Db, password: Annotated[str, Form(max_length=200)]
) -> Response:
    settings = _settings(request)
    token = request.cookies.get(COOKIE, "")
    signin = open_store(settings, account)
    try:
        session = customers.load_session(signin, token, "") if token else None
        if session is None:
            return RedirectResponse(f"{settings.base_path}/my/", 303)
        try:
            with signin:
                customers.set_password(signin, session.customer.id, password)
        except customers.CustomerProblem as exc:
            return _html(pages.message(_brand(conn), "Choose another password", str(exc)), 422)
    finally:
        signin.close()
    return RedirectResponse(f"{settings.base_path}/my/", 303)


@router.post("/sign-out", summary="Sign out (standalone)")
def sign_out(request: Request, account: Account) -> Response:
    settings = _settings(request)
    token = request.cookies.get(COOKIE, "")
    if token:
        signin = open_store(settings, account)
        try:
            with signin:
                customers.end_session(signin, token)
        finally:
            signin.close()
    response = RedirectResponse(f"{settings.base_path}/my/", 303)
    response.delete_cookie(COOKIE, path=settings.base_path or "/")
    return response


def _cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        COOKIE, token, max_age=int(customers.SESSION_LIFETIME.total_seconds()), httponly=True,
        secure=settings.secure_cookies, samesite="lax", path=settings.base_path or "/",
    )  # fmt: skip
