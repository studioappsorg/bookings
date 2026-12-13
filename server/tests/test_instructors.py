"""0.25: keeping instructors told: calendar links, emails when a class changes, a weekly email,
and the Instructors view."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from studioapps.bookings import instructors
from studioapps.bookings.config import Settings
from studioapps.bookings.db import connect

from .conftest import PASSWORD, FakeSMTP
from .test_booking import at, next_monday
from .test_groups import add_group, add_session, place
from .test_notifications import run_worker


def mei(client: TestClient, owner: dict[str, str]) -> dict[str, Any]:
    r = client.post("/api/v1/users", json={"name": "Mei", "email": "mei@example.com", "password": PASSWORD},
                    headers=owner)  # fmt: skip
    assert r.status_code == 201, r.text
    return r.json()


def mail_to(who: str) -> list[Any]:
    return [m for m in FakeSMTP.sent if m["To"] == who]


def body(message: Any) -> str:
    part = message.get_body(("plain",))
    return str(part.get_content()) if part is not None else ""


def test_cover_moves_and_cancels_email_the_instructors(
    client: TestClient, with_email: dict[str, str], settings: Settings
) -> None:
    owner = with_email
    other = mei(client, owner)
    group = add_group(client, owner, max_days_ahead=60)
    session = add_session(client, owner, group["id"], at(next_monday(), 6))
    place(client, owner, session["id"], 1)
    FakeSMTP.sent = []
    # Mei covers the owner's class: both are told (the owner did it, so not the owner).
    client.patch(f"/api/v1/sessions/{session['id']}", json={"user_id": other["id"]}, headers=owner)
    run_worker(settings)
    (to_mei,) = [m for m in mail_to("mei@example.com") if m["Subject"].startswith("You're teaching")]
    assert "covering for" in body(to_mei) and "1 booked of" in body(to_mei)
    # Moved, then cancelled: Mei hears each.
    client.patch(f"/api/v1/sessions/{session['id']}", json={"start": at(next_monday(), 8)}, headers=owner)
    client.post(f"/api/v1/sessions/{session['id']}/cancel", json={"reason": "Floor repairs"}, headers=owner)
    run_worker(settings)
    subjects = [m["Subject"] for m in mail_to("mei@example.com")]
    assert any(s.startswith("New time: Vinyasa") for s in subjects)
    cancelled = next(m for m in mail_to("mei@example.com") if m["Subject"].startswith("Cancelled: Vinyasa"))
    assert "Floor repairs" in body(cancelled)


def test_turning_class_emails_off(client: TestClient, with_email: dict[str, str], settings: Settings) -> None:
    owner = with_email
    other = mei(client, owner)
    client.patch(f"/api/v1/users/{other['id']}", json={"class_emails": False}, headers=owner)
    group = add_group(client, owner, max_days_ahead=60)
    session = add_session(client, owner, group["id"], at(next_monday(), 6), user_id=other["id"])
    FakeSMTP.sent = []
    client.post(f"/api/v1/sessions/{session['id']}/cancel", json={}, headers=owner)
    run_worker(settings)
    assert mail_to("mei@example.com") == []


def test_sending_a_calendar_link(client: TestClient, with_email: dict[str, str], settings: Settings) -> None:
    owner = with_email
    other = mei(client, owner)
    FakeSMTP.sent = []
    r = client.post(f"/api/v1/users/{other['id']}/calendar-link/send", headers=owner)
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    assert url.endswith(".ics") and "/api/v1/feeds/" in url
    (sent,) = mail_to("mei@example.com")
    assert "webcal://" in body(sent) and url in body(sent)
    assert client.get(f"/api/v1/users/{other['id']}/calendar-link", headers=owner).json()["url"] == url
    # The feed has her classes.
    group = add_group(client, owner, max_days_ahead=60)
    add_session(client, owner, group["id"], at(next_monday(), 6), user_id=other["id"])
    feed = client.get(urlsplit(url).path)
    assert feed.status_code == 200 and "Vinyasa (0/" in feed.text


def test_the_weekly_email(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    other = mei(client, owner)
    client.patch(f"/api/v1/users/{other['id']}", json={"weekly_email": True}, headers=owner)
    group = add_group(client, owner, max_days_ahead=60)
    add_session(client, owner, group["id"], at(next_monday(), 6), user_id=other["id"])
    conn = connect(settings.database_path("main"))
    try:
        zone = instructors._zone(conn)
        monday = datetime.combine(next_monday(), datetime.min.time(), zone)
        sunday_late = (monday - timedelta(hours=6)).astimezone(UTC)
        assert instructors.weekly_due(conn, sunday_late - timedelta(hours=4)) == []  # 2 pm: not yet
        ((user, week),) = instructors.weekly_due(conn, sunday_late)
        assert user["email"] == "mei@example.com" and week == next_monday()
        subject, text = instructors.weekly_email(conn, user, week)
        assert subject.startswith("Your classes, week of") and "Vinyasa" in text and "(0 of" in text
    finally:
        conn.close()


def test_the_instructors_view(client: TestClient, owner: dict[str, str]) -> None:
    other = mei(client, owner)
    group = add_group(client, owner, max_days_ahead=60)
    add_session(client, owner, group["id"], at(next_monday(), 6), user_id=other["id"])
    add_session(client, owner, group["id"], at(next_monday(), 8))
    view = client.get(f"/api/v1/instructors?week={next_monday().isoformat()}", headers=owner).json()
    by_name = {p["name"]: p for p in view["people"]}
    assert len(by_name["Mei"]["classes"]) == 1 and by_name["Mei"]["hours_week"] == 1.0
    assert view["week"] == next_monday().isoformat() and view["needs_cover"] == []
    client.patch(f"/api/v1/users/{other['id']}", json={"active": False}, headers=owner)
    view = client.get(f"/api/v1/instructors?week={next_monday().isoformat()}", headers=owner).json()
    assert [s["teacher"] for s in view["needs_cover"]] == ["Mei"]
