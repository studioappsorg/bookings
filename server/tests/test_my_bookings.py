"""
Bookings ·
server/tests/test_my_bookings.py
Tests (0.29, StudioHub F10): customers sign in to see their bookings, standalone with Bookings'
own sign-in, and behind StudioHub with the hub's; and they keep their password when Bookings
joins a hub.
"""

from __future__ import annotations

import re
import sqlite3

from fastapi.testclient import TestClient

from studioapps import customers
from studioapps.bookings.config import Settings
from studioapps.bookings.customer_area import open_store

from .conftest import FakeSMTP, body_of
from .test_booking import at, next_monday
from .test_groups import add_group, add_session


def booked(client: TestClient, owner: dict[str, str]) -> str:
    group = add_group(client, owner, capacity=4, max_days_ahead=60)
    session = add_session(client, owner, group["id"], at(next_monday(), 6))
    client.cookies.clear()
    made = client.post(
        f"/api/v1/public/sessions/{session['id']}/book", json={"name": "Cara", "email": "Cara@Example.com"}
    )
    assert made.status_code == 201, made.text
    return str(made.json()["token"])


def link_in(email_to: str) -> str:
    message = next(m for m in reversed(FakeSMTP.sent) if m["To"] == email_to)
    found = re.search(r"https?://\S+/my/link/(\S+)", body_of(message))
    assert found, body_of(message)
    return found.group(1)


def test_a_customer_signs_in_by_link_and_sees_their_bookings(
    client: TestClient, owner: dict[str, str], with_email: dict[str, str], settings: Settings
) -> None:
    token = booked(client, owner)
    page = client.get("/my/")
    assert page.status_code == 200 and "Sign in" in page.text
    sent = client.post("/my/sign-in", data={"email": "cara@example.com"})
    assert "Check your email" in sent.text
    followed = client.get(f"/my/link/{link_in('cara@example.com')}", follow_redirects=False)
    assert followed.status_code == 303
    mine = client.get("/my/")
    assert "Your bookings" in mine.text and "Vinyasa" in mine.text and f"/manage/{token}" in mine.text

    assert client.post("/my/password", data={"password": "cara's long password"}).status_code in (200, 303)
    client.post("/my/sign-out")
    assert "Sign in" in client.get("/my/").text
    wrong = client.post("/my/sign-in", data={"email": "cara@example.com", "password": "not it at all"})
    assert wrong.status_code == 401
    right = client.post(
        "/my/sign-in", data={"email": "cara@example.com", "password": "cara's long password"}, follow_redirects=False
    )
    assert right.status_code == 303
    assert "Your bookings" in client.get("/my/").text


def test_joining_a_hub_keeps_the_customers_password(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    """Bookings' customers go to the hub with their password hashes (hub.py's export), so the
    same customer signs in at the hub's customer page with the same password."""
    booked(client, owner)
    conn = open_store(settings, settings.account)
    with conn:
        cara = customers.find_or_create(conn, "", "cara@example.com", "Cara")
        customers.set_password(conn, cara.id, "cara's long password")
    exported = customers.export_customers(conn)
    conn.close()

    hub = sqlite3.connect(":memory:")
    hub.row_factory = sqlite3.Row
    customers.ensure_schema(hub)
    customers.import_customers(hub, "acc_HUB", exported)
    assert customers.authenticate(hub, "acc_HUB", "cara@example.com", "cara's long password") is not None
