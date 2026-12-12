"""
Bookings ·
server/studioapps/bookings/deps.py

Request-level plumbing shared by every endpoint: which account the request is for, its
database connection, and who is asking (someone signed in, or an integration's API key).

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import hmac
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Cookie, Depends, Header, Request

from . import tenancy
from .config import Settings
from .db import connect
from .errors import ProblemError
from .people import SESSION_COOKIE, load_session


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


AppSettings = Annotated[Settings, Depends(get_settings)]


def get_account(request: Request) -> str:
    """The account this request is for. Self-hosted: the install's one account. Hosted: the
    subdomain, which must be an account that exists. Behind StudioHub: the one its gateway names."""
    settings: Settings = request.app.state.settings
    if settings.hub:
        from .hub import HUB_ACCOUNT

        named = HUB_ACCOUNT.get()
        if named is None:
            raise ProblemError(404, "no-account", "Open Bookings from StudioHub", None)
        return named
    if not settings.hosted:
        return settings.account
    name = tenancy.from_host(settings, request.headers.get("host", ""))
    if name is None or not tenancy.exists(settings, name):
        raise ProblemError(404, "no-account", "There's no Bookings account here", None)
    return name


Account = Annotated[str, Depends(get_account)]


def get_db(request: Request, account: Account) -> Iterator[sqlite3.Connection]:
    settings: Settings = request.app.state.settings
    conn = connect(tenancy.ready(settings, account))
    try:
        yield conn
    finally:
        conn.close()


Db = Annotated[sqlite3.Connection, Depends(get_db)]

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@dataclass(frozen=True, slots=True)
class Person:
    """Who is making a request: someone signed in, or an integration using an API key (which
    acts with the owner's rights, and needs no CSRF token because it isn't a browser)."""

    id: str
    name: str
    email: str
    role: str
    csrf_token: str | None
    api_key: str | None = None
    team_calendar: bool = True
    """The organisation lets the team see everyone's calendar (`team_calendar`, on by default)."""

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"

    @property
    def manages(self) -> bool:
        """Owner or Manager: sees and runs everyone's bookings, classes and customers."""
        return self.role in ("owner", "manager")

    @property
    def sees_team(self) -> bool:
        """Sees everyone's bookings, classes and free times (changing only their own unless
        they manage)."""
        return self.manages or self.team_calendar

    @property
    def actor(self) -> str:
        """How the audit log names them."""
        return f"api:{self.api_key}" if self.api_key else self.id


def require_user(
    request: Request,
    conn: Db,
    tk_session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
    x_csrf_token: Annotated[str | None, Header()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> Person:
    """The signed-in person. Changes must also carry the session's CSRF token, so other
    websites can't act on someone's behalf. `Authorization: Bearer tkk_…` uses an API key."""
    if authorization and authorization.lower().startswith("bearer "):
        from .apikeys import check

        key = check(conn, authorization[7:].strip())
        if key is None:
            raise ProblemError(401, "bad-api-key", "That API key isn't valid", "It may have been revoked.")
        return Person("api", key["name"], "", "owner", None, key["id"])
    session = load_session(conn, tk_session) if tk_session else None
    if session is None:
        raise ProblemError(401, "unauthorized", "Please log in", None)
    if request.method not in _SAFE_METHODS and not (
        x_csrf_token and hmac.compare_digest(x_csrf_token, session.csrf_token)
    ):
        raise ProblemError(403, "csrf", "Missing security token", "Reload the page and try again.")
    from . import store

    shared = store.organisation(conn)[TEAM_CALENDAR] != "own"
    return Person(session.user_id, session.name, session.email, session.role, session.csrf_token, None, shared)


UserPrincipal = Annotated[Person, Depends(require_user)]

TEAM_CALENDAR = "team_calendar"
"""Organisation setting (store.ORGANISATION_DEFAULTS): "everyone", the team see each other's
calendars, or "own"."""


def require_owner(person: UserPrincipal) -> Person:
    if not person.is_owner:
        raise ProblemError(403, "owner-only", "Only the owner can do this", None)
    return person


OwnerPrincipal = Annotated[Person, Depends(require_owner)]


def require_manager(person: UserPrincipal) -> Person:
    if not person.manages:
        raise ProblemError(403, "manager-only", "Only the owner or a manager can do this", None)
    return person


ManagerPrincipal = Annotated[Person, Depends(require_manager)]


def require_person(person: UserPrincipal) -> Person:
    """Someone actually signed in (not an API key): for things only a person does, like
    changing their own password."""
    if person.api_key:
        raise ProblemError(403, "people-only", "API keys can't do this", None)
    return person


SignedIn = Annotated[Person, Depends(require_person)]
