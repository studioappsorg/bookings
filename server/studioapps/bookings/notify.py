"""
Bookings ·
server/studioapps/bookings/notify.py

The emails: what they say, and sending them. Each email is written when the worker sends it,
from the booking as it stands then, so it never describes a time that has since changed.

The owner can rewrite any of them (Settings → Email → Messages). Wording uses {placeholders}:
see PLACEHOLDERS.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import html
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from . import ics, mail, store
from .config import Settings
from .db import parse_utc, transaction

PLACEHOLDERS = {
    "customer_name": "The customer's name",
    "customer_email": "The customer's email",
    "customer_phone": "The customer's phone number",
    "title": "The booking type, e.g. Consultation",
    "with": "Who it's with",
    "date": "The date, e.g. Thursday 26 November 2026",
    "time": "The time, e.g. 10:00 – 11:00",
    "time_zone": "The time zone those are in",
    "where": "Where: the address, phone arrangement or meeting link",
    "instructions": "The booking type's instructions",
    "form_link": "The form to fill in beforehand",
    "manage_link": "The customer's link to change or cancel",
    "booking_link": "The booking in Bookings (team emails)",
    "answers": "The customer's answers (team emails)",
    "reason": "Why it was cancelled or declined",
    "organisation": "Your organisation's name",
    "staff": "What you call your staff, such as instructor or stylist (Settings > Business)",
}

CUSTOMER = "customer"
TEAM = "team"

DEFAULTS: dict[str, dict[str, tuple[str, str]]] = {
    CUSTOMER: {
        "created": (
            "Booked: {title} on {date}",
            "Hello {customer_name},\n\nYou're booked in.\n\n{title} with {with}\n{date}\n{time} ({time_zone})\n{where}"
            "\n\n{instructions}\n\n{form_link}\n\nNeed to change or cancel? {manage_link}\n\n{organisation}",
        ),
        "requested": (
            "Request received: {title} on {date}",
            "Hello {customer_name},\n\nThanks for your booking request. {with} will confirm it soon, and we'll email "
            "you when they do.\n\n{title}\n{date}\n{time} ({time_zone})\n\nYour request: {manage_link}"
            "\n\n{organisation}",
        ),
        "approved": (
            "Confirmed: {title} on {date}",
            "Hello {customer_name},\n\nYour booking is confirmed.\n\n{title} with {with}\n{date}\n{time} ({time_zone})"
            "\n{where}\n\n{instructions}\n\n{form_link}\n\nNeed to change or cancel? {manage_link}\n\n{organisation}",
        ),
        "declined": (
            "Not available: {title} on {date}",
            "Hello {customer_name},\n\nSorry, {with} can't do {date} at {time}.\n\n{reason}\n\nPlease choose another "
            "time: {manage_link}\n\n{organisation}",
        ),
        "rescheduled": (
            "Moved: {title} is now {date}",
            "Hello {customer_name},\n\nYour booking has moved to:\n\n{title} with {with}\n{date}\n{time} ({time_zone})"
            "\n{where}\n\nNeed to change it again? {manage_link}\n\n{organisation}",
        ),
        "cancelled": (
            "Cancelled: {title} on {date}",
            "Hello {customer_name},\n\nThis booking is cancelled:\n\n{title} with {with}\n{date}\n{time} ({time_zone})"
            "\n\n{reason}\n\n{organisation}",
        ),
        "teacher_changed": (
            "Change of {staff}: {title} on {date}",
            "Hello {customer_name},\n\n{with} is now taking your {title}. Everything else stays the same.\n\n{date}"
            "\n{time} ({time_zone})\n{where}\n\nCan't come now? {manage_link}\n\n{organisation}",
        ),
        "reminder": (
            "Reminder: {title}, {date} at {time}",
            "Hello {customer_name},\n\nA reminder of your booking.\n\n{title} with {with}\n{date}\n{time} ({time_zone})"
            "\n{where}\n\n{instructions}\n\nNeed to change or cancel? {manage_link}\n\n{organisation}",
        ),
    },
    TEAM: {
        "created": (
            "New booking: {customer_name}, {date} {time}",
            "{customer_name} ({customer_email}) booked {title}.\n\n{date}\n{time} ({time_zone})\n{where}\n\n{answers}"
            "\n\n{booking_link}",
        ),
        "requested": (
            "Please approve: {customer_name}, {date} {time}",
            "{customer_name} ({customer_email}) asked to book {title}.\n\n{date}\n{time} ({time_zone})\n\n{answers}\n\n"
            "Approve or decline it here: {booking_link}",
        ),
        "rescheduled": (
            "Moved: {customer_name} is now {date} {time}",
            "{customer_name}'s {title} has moved.\n\nNow: {date}\n{time} ({time_zone})\n\n{booking_link}",
        ),
        "cancelled": (
            "Cancelled: {customer_name}, {date} {time}",
            "{customer_name} cancelled {title}.\n\n{date}\n{time} ({time_zone})\n\n{reason}\n\n{booking_link}",
        ),
    },
}

CUSTOMER_EVENTS = set(DEFAULTS[CUSTOMER])
TEAM_EVENTS = set(DEFAULTS[TEAM])


def templates(conn: sqlite3.Connection) -> dict[str, dict[str, dict[str, Any]]]:
    """Every message, with the owner's wording where they've changed it."""
    saved = store.get(conn, "templates", {}) or {}
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for audience, events in DEFAULTS.items():
        out[audience] = {}
        for event, (subject, body) in events.items():
            mine = saved.get(audience, {}).get(event)
            out[audience][event] = {
                "subject": mine["subject"] if mine else subject,
                "body": mine["body"] if mine else body,
                "changed": bool(mine),
                "enabled": (mine or {}).get("enabled", True),
            }
    return out


def fill(text: str, values: dict[str, str]) -> str:
    """Put the values in; unknown {words} stay as they are. Lines left empty by blank values
    collapse, so an email without instructions has no gap where they'd be."""
    filled = re.sub(r"\{([a-z_]+)\}", lambda m: values.get(m.group(1), m.group(0)), text)
    return re.sub(r"\n{3,}", "\n\n", filled).strip()


@dataclass(slots=True)
class Context:
    settings: Settings
    account: str

    @property
    def base(self) -> str:
        return self.settings.public_url(self.account)

    @property
    def domain(self) -> str:
        return urlsplit(self.base).hostname or "bookings"


def _booking(conn: sqlite3.Connection, booking_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT b.*, u.name AS user_name, u.email AS user_email, u.time_zone AS user_tz, c.name AS customer_name,"
        " c.email AS customer_email, c.phone AS customer_phone, t.instructions, t.form_link, t.phone_direction"
        " FROM bookings b JOIN users u ON u.id = b.user_id JOIN customers c ON c.id = b.customer_id"
        " LEFT JOIN booking_types t ON t.id = b.type_id WHERE b.id = ?",
        (booking_id,),
    ).fetchone()
    return row


def _where(row: sqlite3.Row, confirmed: bool) -> str:
    kind, value = row["location_kind"], row["location_value"]
    if kind == "in_person":
        return f"Where: {value}"
    if kind == "phone":
        if row["phone_direction"] == "they_call":
            return f"Please call {value}" if value else "Please call us"
        return f"We'll call you on {row['customer_phone']}" if row["customer_phone"] else "We'll call you"
    if kind in ("jitsi", "url"):
        return f"Video call: {value}" if confirmed and value else "Video call (the link comes when it's confirmed)"
    return f"Where: {value}" if value else ""


def values(conn: sqlite3.Connection, ctx: Context, row: sqlite3.Row, audience: str) -> dict[str, str]:
    org = store.organisation(conn)
    zone_name = row["customer_tz"] if audience == CUSTOMER else row["user_tz"]
    zone = ZoneInfo(zone_name)
    start, end = parse_utc(row["start_utc"]).astimezone(zone), parse_utc(row["end_utc"]).astimezone(zone)
    clock = "%I:%M %p" if org["time_format"] == "12h" else "%H:%M"

    def t(moment: datetime) -> str:
        return moment.strftime(clock).lstrip("0").lower() if org["time_format"] == "12h" else moment.strftime(clock)

    answers = json.loads(row["answers"])
    shown = "\n".join(
        f"{a['label']}: {('Yes' if a['answer'] else 'No') if isinstance(a['answer'], bool) else a['answer'] or '—'}"
        for a in answers
    )
    return {
        "customer_name": row["customer_name"],
        "customer_email": row["customer_email"],
        "customer_phone": row["customer_phone"] or "",
        "title": row["title"],
        "with": row["user_name"],
        "date": f"{start:%A} {start.day} {start:%B %Y}",
        "time": f"{t(start)} – {t(end)}",
        "time_zone": zone_name.replace("_", " "),
        "where": _where(row, row["status"] == "confirmed"),
        "instructions": row["instructions"] or "",
        "form_link": f"Before you come, please fill in: {row['form_link']}" if row["form_link"] else "",
        "manage_link": f"{ctx.base}/manage/{row['manage_token']}",
        "booking_link": f"{ctx.base}/bookings/{row['id']}",
        "answers": shown,
        "reason": f"Reason: {row['cancel_reason']}" if row["cancel_reason"] else "",
        "organisation": org["name"],
        "staff": store.staff_word(conn),
    }


def render_html(text: str, accent: str, button: tuple[str, str] | None) -> str:
    """A plain, readable HTML version: the text in paragraphs, links clickable, and the main
    link as a button."""
    paragraphs = []
    for block in text.split("\n\n"):
        escaped = html.escape(block).replace("\n", "<br>")
        escaped = re.sub(r"(https?://[^\s<]+)", r'<a href="\1" style="color:' + accent + r'">\1</a>', escaped)
        paragraphs.append(f'<p style="margin:0 0 16px">{escaped}</p>')
    if button:
        label, link = button
        paragraphs.append(
            f'<p style="margin:24px 0"><a href="{html.escape(link)}" style="background:{accent};color:#fff;'
            f'padding:12px 20px;border-radius:8px;text-decoration:none;font-weight:600">{html.escape(label)}</a></p>'
        )
    return (
        '<!doctype html><html><body style="margin:0;padding:24px;background:#f4f1ea">'
        '<div style="max-width:560px;margin:0 auto;background:#fff;border-radius:12px;padding:28px;'
        'font:15px/1.55 -apple-system,Segoe UI,Roboto,Arial,sans-serif;color:#2f2a22">'
        + "".join(paragraphs)
        + "</div></body></html>"
    )


def calendar_file(conn: sqlite3.Connection, ctx: Context, row: sqlite3.Row, audience: str) -> str:
    vals = values(conn, ctx, row, audience)
    summary = (
        f"{row['title']} with {row['user_name']}" if audience == CUSTOMER else f"{row['title']}: {row['customer_name']}"
    )
    link = vals["manage_link"] if audience == CUSTOMER else vals["booking_link"]
    description = "\n".join(filter(None, [vals["where"], vals["instructions"], link]))
    event = ics.from_booking(dict(row), domain=ctx.domain, summary=summary, description=description, url=link)
    if row["location_kind"] in ("jitsi", "url") and row["status"] != "confirmed":
        event.location = ""
    return ics.calendar([event], method="CANCEL" if event.cancelled else "PUBLISH")


def compose(
    conn: sqlite3.Connection, ctx: Context, booking_id: str, audience: str, event: str
) -> dict[str, Any] | None:
    """The email for this booking and event, or None when there's nothing to send (the owner
    turned that message off, or the booking has gone)."""
    row = _booking(conn, booking_id)
    if row is None:
        return None
    template = templates(conn)[audience].get(event)
    if template is None or not template["enabled"]:
        return None
    vals = values(conn, ctx, row, audience)
    subject = fill(template["subject"], vals).replace("\n", " ")
    text = fill(template["body"], vals)
    org = store.organisation(conn)
    if audience == CUSTOMER:
        to = row["customer_email"]
        button = None if row["status"] in ("cancelled",) else ("See or change your booking", vals["manage_link"])
    else:
        to = row["user_email"]
        button = ("Open the booking", vals["booking_link"])
    attach = event not in ("declined",) and not (event == "requested" and audience == CUSTOMER)
    return {
        "to": to,
        "subject": subject,
        "text": text,
        "html": render_html(text, org["accent"], button),
        "ics": calendar_file(conn, ctx, row, audience) if attach else None,
        "reply_to": row["user_email"] if audience == CUSTOMER else row["customer_email"],
    }


def send(conn: sqlite3.Connection, ctx: Context, booking_id: str, audience: str, event: str) -> bool:
    """Compose and send now. False when there was nothing to send (or email isn't set up yet:
    those are let go rather than sent late, once it is). Behind StudioHub it always goes, through
    the hub."""
    if not mail.configured(conn, ctx.settings):
        return False
    message = compose(conn, ctx, booking_id, audience, event)
    if message is None or message["to"].endswith("@invalid"):
        return False
    attachments = []
    if message["ics"]:
        method = "CANCEL" if "METHOD:CANCEL" in message["ics"] else "PUBLISH"
        attachments.append(("booking.ics", message["ics"].encode(), f"text/calendar; method={method}"))
    mail.send(
        conn,
        ctx.settings,
        message["to"],
        message["subject"],
        message["text"],
        message["html"],
        reply_to=message["reply_to"],
        attachments=[(n, c, m.split(";")[0]) for n, c, m in attachments],
        account=ctx.account,
    )
    return True


def preview(
    conn: sqlite3.Connection, ctx: Context, audience: str, event: str, subject: str, body: str
) -> dict[str, str]:
    """How a message would read, with made-up booking details."""
    org = store.organisation(conn)
    sample = {
        "customer_name": "Cara Customer", "customer_email": "cara@example.com", "customer_phone": "0400 000 000",
        "title": "Consultation", "with": "Sam Smith", "date": "Thursday 26 November 2026", "time": "10:00 – 11:00",
        "time_zone": "Australia/Perth", "where": "Where: 12 Hay Street, Perth",
        "instructions": "Parking is behind the building.", "form_link": "", "manage_link": f"{ctx.base}/manage/…",
        "booking_link": f"{ctx.base}/bookings/…", "answers": "What would you like to talk about?: My plans",
        "reason": "", "organisation": org["name"], "staff": store.staff_word(conn),
    }  # fmt: skip
    text = fill(body, sample)
    return {"subject": fill(subject, sample), "text": text, "html": render_html(text, org["accent"], None)}


# --------------------------------------------------------------------------- waiting lists


def offer_link(ctx: Context, entry: sqlite3.Row, needs_credit: bool) -> str:
    """Where to take an offered place: the member area for a class that needs a pack (signed in,
    with a class from their pack), else Bookings' own offer page."""
    if needs_credit:
        parts = urlsplit(ctx.base)
        return f"{parts.scheme}://{parts.netloc}/members/my/book"
    return f"{ctx.base}/book/offer/{entry['token']}"


def send_offer(conn: sqlite3.Connection, ctx: Context, entry_id: str) -> bool:
    """Email someone on a waiting list that a place is theirs if they take it in time."""
    row = conn.execute(
        "SELECT w.*, c.name AS customer_name, c.email AS customer_email, s.title, s.start_utc, s.end_utc,"
        " t.needs_credit FROM waitlist w JOIN customers c ON c.id = w.customer_id"
        " JOIN group_sessions s ON s.id = w.session_id JOIN booking_types t ON t.id = s.type_id WHERE w.id = ?",
        (entry_id,),
    ).fetchone()
    if row is None or row["status"] != "offered" or not mail.configured(conn, ctx.settings):
        return False
    if row["customer_email"].endswith("@invalid"):
        return False
    org = store.organisation(conn)
    try:
        zone = ZoneInfo(row["customer_tz"] or org.get("time_zone") or "UTC")
    except Exception:  # an unknown zone
        zone = ZoneInfo("UTC")
    start, until = parse_utc(row["start_utc"]).astimezone(zone), parse_utc(row["offer_until"]).astimezone(zone)

    def t(moment: datetime) -> str:
        if org["time_format"] == "12h":
            return moment.strftime("%I:%M %p").lstrip("0").lower()
        return moment.strftime("%H:%M")

    link = offer_link(ctx, row, bool(row["needs_credit"]))
    day = f"{start:%A} {start.day} {start:%B}"
    subject = f"A place is free: {row['title']}, {day}"
    how = ("Book it in the member area, with a class from your pack" if row["needs_credit"]
           else "Take it here")  # fmt: skip
    text = (
        f"Hello {row['customer_name']},\n\nA place has come free in {row['title']} on {day} at {t(start)}"
        f" ({str(zone).replace('_', ' ')}), and it's yours if you want it.\n\n{how} by {t(until)}"
        f"{'' if until.date() == start.date() else f' on {until:%A} {until.day} {until:%B}'}:"
        f" after that it goes to the next person.\n\n{link}\n\n{org['name']}"
    )
    mail.send(conn, ctx.settings, row["customer_email"], subject, text,
              render_html(text, org["accent"], ("Take the place", link)), account=ctx.account)  # fmt: skip
    return True


# --------------------------------------------------------------------------- instructors


def send_instructor(conn: sqlite3.Connection, ctx: Context, payload: dict[str, Any]) -> bool:
    """Tell an instructor about a change to one of their classes (instructors.py)."""
    from . import instructors

    if not mail.configured(conn, ctx.settings):
        return False
    made = instructors.change_email(conn, payload)
    if made is None:
        return False
    user, subject, text = made
    org = store.organisation(conn)
    link = f"{ctx.base}/sessions/{payload['session_id']}"
    html_body = render_html(text, org["accent"], ("See the class", link))
    mail.send(conn, ctx.settings, user["email"], subject, text, html_body, account=ctx.account)
    return True


def send_weekly(conn: sqlite3.Connection, ctx: Context) -> int:
    """Next week's classes to everyone who asked for them (Sunday afternoon). Returns how many."""
    from . import instructors

    if not mail.configured(conn, ctx.settings):
        return 0
    org = store.organisation(conn)
    sent = 0
    for user, monday in instructors.weekly_due(conn):
        subject, text = instructors.weekly_email(conn, user, monday)
        mail.send(conn, ctx.settings, user["email"], subject, text, render_html(text, org["accent"], None),
                  account=ctx.account)  # fmt: skip
        with transaction(conn):
            conn.execute("UPDATE users SET weekly_sent = ? WHERE id = ?", (monday.isoformat(), user["id"]))
        sent += 1
    return sent


def send_calendar_link(conn: sqlite3.Connection, settings: Any, account: str, user: sqlite3.Row, url: str) -> None:
    """Email someone their calendar link: one tap on a phone to subscribe."""
    org = store.organisation(conn)
    webcal = "webcal://" + url.split("://", 1)[-1]
    text = (
        f"Hello {user['name'] or 'there'},\n\nHere's your {org['name']} calendar. Open this email on your"
        " phone and tap Add to calendar: your classes appear in your calendar app and keep themselves up to"
        f" date, cover and cancellations included.\n\n{webcal}\n\nFor Google Calendar on a computer: Other"
        f" calendars, +, From URL, and paste this:\n{url}\n\nKeep the link to yourself: anyone with it can see"
        f" your schedule.\n\n{org['name']}"
    )
    mail.send(conn, settings, user["email"], f"Your {org['name']} calendar", text,
              render_html(text, org["accent"], ("Add to calendar", webcal)), account=account)  # fmt: skip
