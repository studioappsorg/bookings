"""
Bookings ·
server/studioapps/bookings/credits.py

Classes that need a pack or membership (a group type with `needs_credit`, behind StudioHub with
Members). Members keeps the credits; Bookings asks it, through the hub, to hold some for a place,
and later to use them or give them back.

A place's `credit`:

- `held`: Members is holding them for this place (`credit_ref` names the hold).
- `use` / `return`: decided, and waiting to tell Members. Set in the same transaction as what
  decided it (a cancel, the class ending), then sent straight after and by the worker until
  Members has it, so nothing is lost when Members can't be reached for a moment.
- `used` / `returned`: Members has it.
- `waived`: staff booked it without using a class.

Cancelling at least `credit_cutoff` minutes (organisation setting, 2 hours unless changed) before
the class gives the classes back; later, or not coming, uses them. A cancelled session gives
everyone's back.

Members books places itself (from the member area, where the member is signed in), holding the
classes first and passing its `credit_ref`; staff booking here hold them through the hub with the
place's id as the ref.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from . import store
from .config import Settings
from .db import parse_utc, transaction, utc_text
from .errors import ProblemError

log = logging.getLogger("bookings.credits")

TIMEOUT = 15
ASK: Any = None
"""Tests: a function(url, json=..., headers=..., timeout=...) returning a response-like object."""

SETTLE_AFTER = timedelta(minutes=30)
"""Places in a class that ended this long ago use their classes (unless staff decided otherwise)."""


class Unavailable(ProblemError):
    def __init__(self, detail: str = "") -> None:
        super().__init__(503, "members-unavailable", "Couldn't check their classes with Members just now",
                         detail or "Please try again in a moment.")  # fmt: skip


def active(settings: Settings | None) -> bool:
    """Behind StudioHub, where Members can be asked."""
    return bool(settings is not None and settings.hub and settings.hub_url and settings.app_credential)


def needs(settings: Settings | None, kind: sqlite3.Row | None) -> bool:
    return bool(kind is not None and kind["kind"] == "group" and kind["needs_credit"] and active(settings))


def ask(settings: Settings, account: str, name: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Ask Members (through the hub). Returns (status, answer) for an answer; raises Unavailable
    when there's none."""
    from urllib.parse import quote

    import httpx

    from .hub import SLUG

    post = ASK or httpx.post
    url = f"{settings.hub_url}/_hub/api/apps/{SLUG}/accounts/{quote(account)}/ask/members/{name}"
    try:
        reply = post(url, json=body, headers={"Authorization": f"Bearer {settings.app_credential}"}, timeout=TIMEOUT)
    except httpx.HTTPError as error:
        raise Unavailable(str(error)[:200]) from None
    try:
        answer = reply.json() if reply.content else {}
    except ValueError:
        answer = {}
    if reply.status_code >= 500 or reply.status_code in (401, 403):
        raise Unavailable(str(answer.get("title") or f"StudioHub said {reply.status_code}"))
    return reply.status_code, answer if isinstance(answer, dict) else {}


def hold(
    settings: Settings, account: str, *, ref: str, email: str, name: str, kind: sqlite3.Row, start_utc: str,
    detail: str,
) -> dict[str, Any]:  # fmt: skip
    """Hold the classes a place in this type needs. Raises 409 `no-credit` (with Members' list
    of packs that would do) when they haven't enough."""
    status, answer = ask(settings, account, "credits.hold", {
        "email": email, "name": name, "kind": kind["credit_kind"], "count": int(kind["credit_cost"]),
        "ref": ref, "at": start_utc, "detail": detail[:200],
    })  # fmt: skip
    if status == 409:
        raise ProblemError(
            409, "no-credit", "No classes left to book with",
            str(answer.get("detail") or "They need a pack or membership to book this."),
            member=bool(answer.get("member")), packs=answer.get("packs") or [],
        )  # fmt: skip
    if status >= 300:
        raise ProblemError(422, "credit-refused", "Members wouldn't hold a class for this",
                           str(answer.get("detail") or answer.get("title") or ""))  # fmt: skip
    return answer


def give_back_now(settings: Settings, account: str, ref: str, note: str) -> None:
    """Undo a hold made for a place that then couldn't be booked. Best effort: logged if not."""
    try:
        ask(settings, account, "credits.return", {"ref": ref, "note": note[:300]})
    except ProblemError:
        log.warning("Couldn't give back the hold %s for %s", ref, account)


# ---------------------------------------------------------------------------
# Deciding (inside the transaction that cancels, ends or marks the place)


def late(conn: sqlite3.Connection, booking: sqlite3.Row, moment: datetime | None = None) -> bool:
    """Too close to the class to get the classes back."""
    cutoff = int(store.organisation(conn).get("credit_cutoff", 120))
    return parse_utc(booking["start_utc"]) - (moment or datetime.now(UTC)) < timedelta(minutes=cutoff)


def decide(conn: sqlite3.Connection, booking_id: str, what: str) -> None:
    """Mark a place's held classes to be used or returned ('use' or 'return'). Call inside a
    transaction; `settle` tells Members afterwards."""
    conn.execute(
        "UPDATE bookings SET credit = ?, credit_tries = 0 WHERE id = ? AND credit = 'held'", (what, booking_id)
    )


def on_cancel(conn: sqlite3.Connection, booking: sqlite3.Row, actor: str, moment: datetime | None = None,
              give_back: bool | None = None) -> None:  # fmt: skip
    """A place was cancelled. A customer or member gets the classes back if it's early enough;
    staff choose (`give_back`), and by default give them back."""
    if booking["credit"] != "held":
        return
    if give_back is None:
        give_back = not late(conn, booking, moment) if actor in ("customer", "member") else True
    decide(conn, booking["id"], "return" if give_back else "use")


def finished(conn: sqlite3.Connection, moment: datetime | None = None) -> int:
    """Places in classes that have ended use their held classes. Returns how many."""
    before = (moment or datetime.now(UTC)) - SETTLE_AFTER
    cur = conn.execute(
        "UPDATE bookings SET credit = 'use', credit_tries = 0 WHERE credit = 'held' AND end_utc <= ?",
        (utc_text(before),),
    )
    return cur.rowcount


# ---------------------------------------------------------------------------
# Telling Members


def settle(conn: sqlite3.Connection, settings: Settings | None, account: str, only: str | None = None) -> int:
    """Send what's been decided ('use', 'return') to Members. Returns how many it took."""
    if settings is None or not active(settings):
        return 0
    rows = conn.execute(
        "SELECT b.*, s.title AS session_title FROM bookings b LEFT JOIN group_sessions s ON s.id = b.session_id"
        " WHERE b.credit IN ('use', 'return') AND b.credit_tries < 50" + (" AND b.id = ?" if only else "") +
        " ORDER BY b.updated_at LIMIT 100",
        (only,) if only else (),
    ).fetchall()  # fmt: skip
    done = 0
    for b in rows:
        name = "credits.use" if b["credit"] == "use" else "credits.return"
        note = b["cancel_reason"] or ("" if b["status"] != "no_show" else "Didn't come")
        try:
            status, _ = ask(settings, account, name, {"ref": b["credit_ref"], "note": note[:300]})
        except ProblemError:
            status = 0
        with transaction(conn):
            if 200 <= status < 300:
                conn.execute(
                    "UPDATE bookings SET credit = ? WHERE id = ? AND credit = ?",
                    ("used" if b["credit"] == "use" else "returned", b["id"], b["credit"]),
                )
                done += 1
            else:
                conn.execute("UPDATE bookings SET credit_tries = credit_tries + 1 WHERE id = ?", (b["id"],))
    return done


def for_view(row: sqlite3.Row) -> dict[str, Any]:
    """How a place stands with its classes, for the staff screens."""
    return {"state": row["credit"], "count": row["credit_count"]}


# ---------------------------------------------------------------------------
# For the API


def account_of(request: Any) -> tuple[Settings | None, str]:
    """The settings and hub account name for a request (empty name when not behind the hub)."""
    from .hub import HUB_ACCOUNT

    return getattr(request.app.state, "settings", None), HUB_ACCOUNT.get() or ""


def staff_place(conn: sqlite3.Connection, request: Any, place: Any, use_credit: bool = True) -> str:
    """Staff giving someone a place: for a class that needs a pack, hold their classes first
    (or book it without one). Returns the place's id."""
    from . import sessions
    from .ids import new_id

    settings, account = account_of(request)
    session = sessions.get(conn, place.session_id)
    kind = conn.execute("SELECT * FROM booking_types WHERE id = ?", (session["type_id"],)).fetchone()
    if not needs(settings, kind) or not account:
        return str(sessions.add_place(conn, place))
    assert settings is not None and kind is not None
    if not use_credit:
        place.credit = "waived"
        return str(sessions.add_place(conn, place))
    place.booking_id = new_id("booking")
    place.credit_ref, place.credit, place.credit_count = place.booking_id, "held", int(kind["credit_cost"])
    hold(settings, account, ref=place.booking_id, email=place.customer.email, name=place.customer.name, kind=kind,
         start_utc=session["start_utc"], detail=session_detail(conn, session))  # fmt: skip
    try:
        return str(sessions.add_place(conn, place))
    except Exception:
        give_back_now(settings, account, place.booking_id, "The place couldn't be booked")
        raise


def session_detail(conn: sqlite3.Connection, session: sqlite3.Row) -> str:
    """ "Vinyasa, Thu 18 Dec 5:30 pm", in the organisation's time and format."""
    from zoneinfo import ZoneInfo

    org = store.organisation(conn)
    try:
        zone = ZoneInfo(org.get("time_zone") or "UTC")
    except Exception:  # an unknown zone saved long ago
        zone = ZoneInfo("UTC")
    local = parse_utc(session["start_utc"]).astimezone(zone)
    clock = local.strftime("%-I:%M %p").lower() if org.get("time_format") == "12h" else local.strftime("%H:%M")
    return f"{session['title']}, {local.strftime('%a %-d %b')} {clock}"


def settle_now(conn: sqlite3.Connection, request: Any, booking_id: str) -> None:
    """Tell Members straight away what was decided for a place (the worker tries again if not)."""
    settings, account = account_of(request)
    if account:
        settle(conn, settings, account, only=booking_id)
