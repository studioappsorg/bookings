"""
Bookings ·
server/studioapps/bookings/api/instructors.py

The Instructors view: who teaches what in a week, their hours this week and month, and the classes
that need cover. For the owner and managers, and for the team when they can see each other's
calendars (Settings > Organisation).

Adding and removing instructors happens here too, in one step each, for the owner and managers:

- **Add:** a name and an email. They can be put on the timetable at once, and get their calendar
  link and (if ticked) the Sunday email. They needn't sign in. Ticking "Can sign in" behind
  StudioHub asks the hub to invite them with Bookings only (hub 0.14 people API).
- **Remove:** their classes go to whoever's chosen (timetable and sessions to come, with the
  change-of-teacher email), or are left needing cover; they're switched off, so their history
  stays; and behind StudioHub, the hub takes Bookings away from them (only Bookings).

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import secrets
import sqlite3
from datetime import UTC, date, datetime
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Request
from pydantic import EmailStr, Field

from .. import audit, instructors, people, sessions, store
from ..db import now, transaction
from ..deps import Account, Db, UserPrincipal
from ..errors import ProblemError
from ..schemas import Strict, normalise_email

router = APIRouter(prefix="/instructors", tags=["Team"])
"""Under /instructors for the apps already using it; the page is named by the business (staff_many)."""


@router.get("", summary="Who teaches what this week")
def overview(conn: Db, person: UserPrincipal, week: date | None = None) -> dict[str, Any]:
    """`week`: any day in it (organisation time); this week if left out."""
    if not person.sees_team:
        raise ProblemError(403, "manager-only", "Only the owner or a manager can see this", None)
    zone = instructors._zone(conn)
    day = week or datetime.now(UTC).astimezone(zone).date()
    out = instructors.overview(conn, instructors.week_start(day))
    out["organisation"] = store.organisation(conn).get("name", "")
    return out


# ---------------------------------------------------------------------------
# Adding and removing instructors


class InstructorIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    email: EmailStr
    sign_in: bool = False
    """Behind StudioHub: invite them to sign in to Bookings (as a team member)."""
    weekly_email: bool = True
    send_link: bool = True
    """Email them their calendar link now."""


def _hub_call(request: Request, method: str, path: str, **kwargs: Any) -> httpx.Response:
    settings = request.app.state.settings
    transport = getattr(request.app.state, "hub_transport", None)
    try:
        with httpx.Client(timeout=15, transport=transport) as client:
            return client.request(
                method, f"{settings.hub_url}/_hub/api/apps/bookings{path}",
                headers={"Authorization": f"Bearer {settings.app_credential}"}, **kwargs,
            )  # fmt: skip
    except httpx.HTTPError as error:
        raise ProblemError(502, "hub-unreachable", "StudioHub couldn't be reached", str(error)) from None


def _behind_hub(request: Request) -> bool:
    settings = request.app.state.settings
    return bool(settings.hub and settings.hub_url and settings.app_credential)


def _asker_hub_id(conn: sqlite3.Connection, person: UserPrincipal) -> str:
    row = conn.execute("SELECT hub_user_id FROM users WHERE id = ?", (person.id,)).fetchone()
    return str(row["hub_user_id"] or "") if row else ""


def _manager(person: UserPrincipal) -> None:
    if not person.manages:
        raise ProblemError(403, "manager-only", "Only the owner or a manager can add or remove staff", None)


@router.post("", status_code=201, summary="Add a team member (instructor, stylist…)")
def add_instructor(
    body: InstructorIn, request: Request, conn: Db, account: Account, person: UserPrincipal
) -> dict[str, Any]:
    """`invited`: StudioHub emailed them an invite to sign in. `problem`: they were added, but
    something after that didn't work (the invite, or the calendar email), in words to show."""
    from .. import mail, notify
    from .users import _link

    _manager(person)
    email = normalise_email(str(body.email))
    hub = _behind_hub(request)
    if body.sign_in and not hub:
        raise ProblemError(422, "sign-in-in-team", "Give them a sign-in in Settings › Team",
                           "Without StudioHub, sign-ins have a starting password, set in Settings › Team.")  # fmt: skip
    org = store.organisation(conn)
    with transaction(conn):
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if row is not None and row["active"]:
            raise ProblemError(409, "already-here", "Already on the team", f"{email} is already on the team.")
        if row is None:
            user_id = people.create_user(
                conn, email=email, name=body.name.strip(), password=None, role="user",
                time_zone=org["time_zone"] or "UTC", signs_in_with="studio" if hub else "password",
            )  # fmt: skip
        else:  # someone who left, back again
            user_id = row["id"]
            conn.execute("UPDATE users SET active = 1, name = ? WHERE id = ?", (body.name.strip(), user_id))
        conn.execute(
            "UPDATE users SET weekly_email = ?, feed_token = COALESCE(feed_token, ?) WHERE id = ?",
            (int(body.weekly_email), secrets.token_urlsafe(24), user_id),
        )
        audit.record(conn, person.actor, "user.added", user_id, via="instructors", sign_in=body.sign_in)
    problems: list[str] = []
    invited = False
    if body.sign_in:
        try:
            answer = _hub_call(request, "PUT", f"/accounts/{account}/people", json={
                "name": body.name.strip(), "email": email, "role": "user", "by": _asker_hub_id(conn, person),
            })  # fmt: skip
            if answer.status_code == 404 and b"people" not in answer.content:
                problems.append("StudioHub needs updating (to 0.14.0) before it can invite them to sign in.")
            elif answer.status_code >= 300:
                try:
                    said = answer.json()
                    detail = str(said.get("detail") or said.get("title") or "")
                except ValueError:
                    detail = ""
                problems.append(f"StudioHub didn't invite them ({detail or answer.status_code}).")
            else:
                found = answer.json()
                invited = bool(found.get("invited"))
                with transaction(conn):
                    conn.execute("UPDATE users SET invited_at = ? WHERE id = ?", (now(), user_id))
                if found.get("email_problem"):
                    problems.append("StudioHub couldn't email the invite. Ask them to sign in with their email.")
        except ProblemError as error:
            problems.append(f"{error.title}, so they weren't invited to sign in. They can still teach.")
    if body.send_link:
        settings = request.app.state.settings
        if mail.configured(conn, settings):
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            try:
                notify.send_calendar_link(conn, settings, account, row, _link(conn, request, account, row))
            except Exception:  # added either way; say so
                problems.append("Their calendar link couldn't be emailed. Send it again from their card.")
        else:
            problems.append("Email isn't set up, so their calendar link wasn't sent.")
    return {"id": user_id, "name": body.name.strip(), "email": email, "invited": invited,
            "problem": " ".join(problems)}  # fmt: skip


class RemoveIn(Strict):
    hand_to: str = ""
    """Who takes their classes: a team member's id. Empty: they're left needing cover."""
    notify: bool = True
    """Email people booked on their classes about the new teacher."""


@router.post("/{user_id}/remove", summary="Remove a team member")
def remove_instructor(user_id: str, body: RemoveIn, request: Request, conn: Db, account: Account,
                      person: UserPrincipal) -> dict[str, Any]:  # fmt: skip
    """Their history stays (they're switched off, not deleted). `handed`: classes to come now
    taught by `hand_to`; `needs_cover`: classes to come that still need someone."""
    _manager(person)
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        raise ProblemError(404, "not-found", "Nobody on the team has that id", None)
    if user_id == person.id:
        raise ProblemError(409, "cant-remove-self", "You can't remove yourself", None)
    if row["role"] == "owner":
        raise ProblemError(409, "owner", "They own Bookings", "Change owners in StudioHub or Settings › Team.")
    if body.hand_to:
        to = conn.execute("SELECT * FROM users WHERE id = ? AND active = 1", (body.hand_to,)).fetchone()
        if to is None or body.hand_to == user_id:
            raise ProblemError(422, "hand-to", "Choose someone on the team to take their classes", None)
    # The hub first: if it won't, nothing here has changed.
    if row["hub_user_id"] and _behind_hub(request):
        answer = _hub_call(request, "DELETE", f"/accounts/{account}/people/{row['hub_user_id']}",
                           params={"by": _asker_hub_id(conn, person)})  # fmt: skip
        if answer.status_code == 409:
            raise ProblemError(409, "looks-after-account", f"{row['name']} looks after your StudioHub account",
                               "Take Bookings away from them in StudioHub, under People.")  # fmt: skip
        if answer.status_code >= 300:
            raise ProblemError(502, "hub-refused", "StudioHub didn't take Bookings away from them",
                               answer.text[:300])  # fmt: skip
    handed = 0
    stuck = 0
    upcoming = conn.execute(
        "SELECT id FROM group_sessions WHERE user_id = ? AND status = 'scheduled' AND start_utc > ? ORDER BY start_utc",
        (user_id, now()),
    ).fetchall()
    if body.hand_to:
        with transaction(conn):
            conn.execute(
                "UPDATE timetable SET user_id = ?, updated_at = ? WHERE user_id = ?"
                " AND (ends_on IS NULL OR ends_on >= ?)",
                (body.hand_to, now(), user_id, now()[:10]),
            )
        for s in upcoming:
            try:
                sessions.change(conn, s["id"], sessions.SessionChange(user_id=body.hand_to, notify=body.notify,
                                                                      actor=person.actor))  # fmt: skip
                handed += 1
            except ProblemError:  # they're already teaching something then
                stuck += 1
    else:
        stuck = len(upcoming)
    with transaction(conn):
        conn.execute("UPDATE users SET active = 0, invited_at = NULL WHERE id = ?", (user_id,))
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        audit.record(conn, person.actor, "user.removed", user_id, via="instructors", hand_to=body.hand_to or None,
                     handed=handed)  # fmt: skip
    return {"handed": handed, "needs_cover": stuck}
