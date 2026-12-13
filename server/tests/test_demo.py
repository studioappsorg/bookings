"""The Demo module's sample business (demo.py): Swan River Yoga's team, timetable and classes.

`tests/demo/bookings-demo.json` is Demo's document for Bookings, made with
`studio-demo build --app bookings --now 2026-12-12T07:30:00Z` (studioappsorg/demo). Make it again
when the format or the sample business changes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from studioapps.bookings import timetable
from studioapps.bookings.config import Settings
from studioapps.bookings.db import connect, parse_utc

from .test_hub import BASE, IDS, _fresh, app, behind, person, signed

__all__ = ["_fresh", "app", "behind"]

DOC: dict[str, Any] = json.loads((Path(__file__).parent / "demo" / "bookings-demo.json").read_text())
LOAD = "/_studio/accounts/acme/demo/load"


def body(**changes: Any) -> dict[str, Any]:
    return {**DOC, "business": {"name": "Swan River Yoga", "time_zone": "Australia/Perth"},
            "people": {"priya": "usr_priya"}, "refs": {}, "replace": False, **changes}  # fmt: skip


def provision(app: TestClient) -> None:
    app.post("/_studio/accounts/acme/provision", json={"account_id": IDS["acme"]}, headers=signed()).raise_for_status()


def count(behind: Settings, sql: str, *args: Any) -> int:
    conn = connect(behind.database_path("acme"))
    try:
        return int(conn.execute(sql, args).fetchone()[0])
    finally:
        conn.close()


def test_loads_the_team_timetable_and_classes(app: TestClient, behind: Settings) -> None:
    provision(app)
    assert app.get("/_studio/manifest").json()["demo"] == {"format": 1}
    assert app.get("/_studio/accounts/acme/demo", headers=signed()).json() == {"empty": True, "format": 1}
    r = app.post(LOAD, json=body(), headers=signed())
    assert r.status_code == 200, r.text
    result = r.json()
    records = DOC["records"]
    assert result["counts"]["sessions"] == len(records["sessions"])
    assert result["counts"]["places"] == len(records["places"])
    assert result["warnings"] == []
    assert app.get("/_studio/accounts/acme/demo", headers=signed()).json()["empty"] is False
    # Priya is the hub's person; the other instructors are team members who don't sign in.
    assert count(behind, "SELECT COUNT(*) FROM users WHERE hub_user_id = 'usr_priya'") == 1
    assert count(behind, "SELECT COUNT(*) FROM users WHERE password_hash = '!demo'") == len(records["team"]) - 1
    assert count(behind, "SELECT COUNT(*) FROM outbox") == 0  # nobody told about the past
    # The timetable worker doesn't make the loaded dates again.
    conn = connect(behind.database_path("acme"))
    try:
        before = count(behind, "SELECT COUNT(*) FROM group_sessions")
        with conn:
            timetable.fill(conn, moment=parse_utc("2026-12-12T07:30:00Z"))  # the document's "now"
        assert count(behind, "SELECT COUNT(*) FROM group_sessions") > before  # the weeks after the loaded ones
        assert count(behind, "SELECT COUNT(*) FROM timetable_skips") == 0  # nothing clashed
        doubled = conn.execute(
            "SELECT COUNT(*) FROM (SELECT timetable_id, occurs_on FROM group_sessions WHERE timetable_id IS NOT NULL"
            " GROUP BY timetable_id, occurs_on HAVING COUNT(*) > 1)"
        ).fetchone()[0]
        assert doubled == 0
    finally:
        conn.close()
    # The owner sees the classes like any others.
    sessions = app.get(
        f"{BASE}/sessions",
        params={"start": records["sessions"][-1]["start"][:10], "end": "2027-01-31"},
        headers=person(),
    )
    assert sessions.status_code == 200, sessions.text


def test_only_into_an_empty_account_unless_replacing(app: TestClient, behind: Settings) -> None:
    provision(app)
    assert app.post(LOAD, json=body(), headers=signed()).status_code == 200
    assert app.post(LOAD, json=body(), headers=signed()).status_code == 409
    again = app.post(LOAD, json=body(replace=True), headers=signed())
    assert again.status_code == 200, again.text
    assert count(behind, "SELECT COUNT(*) FROM group_sessions") == len(DOC["records"]["sessions"])
    assert count(behind, "SELECT COUNT(*) FROM users WHERE password_hash = '!demo'") == len(DOC["records"]["team"]) - 1
    assert app.post(LOAD, json=body()).status_code == 401
    assert app.post(LOAD, json=body(format=2, replace=True), headers=signed()).status_code == 422


def test_classes_that_need_packs_their_places_and_waiting_lists(app: TestClient, behind: Settings) -> None:
    provision(app)
    records = {**DOC["records"]}
    records["types"] = [{**t, "needs_credit": True} if t["kind"] == "group" else t for t in records["types"]]
    records["team"] = [{**m, "weekly_email": m["key"] == "priya"} for m in records["team"]]
    future = next(s for s in records["sessions"] if s["start"] > "2026-12-20")
    first, second = records["places"][0], records["places"][1]
    records["places"] = [{**first, "credit": "used", "credit_ref": "demo-p-00001"},
                         {**second, "credit": "waived"}, *records["places"][2:]]  # fmt: skip
    records["waitlist"] = [
        {"key": "w-1", "session": future["key"], "customer": "daniel", "status": "offered"},
        {"key": "w-2", "session": future["key"], "customer": records["customers"][1]["key"]},
    ]
    r = app.post(LOAD, json=body(records=records), headers=signed())
    assert r.status_code == 200, r.text
    assert r.json()["counts"]["waitlist"] == 2
    assert count(behind, "SELECT COUNT(*) FROM booking_types WHERE kind = 'group' AND needs_credit = 1") > 0
    assert count(behind, "SELECT COUNT(*) FROM bookings WHERE credit = 'used' AND credit_ref = 'demo-p-00001'") == 1
    assert count(behind, "SELECT COUNT(*) FROM bookings WHERE credit = 'waived'") == 1
    assert count(behind, "SELECT COUNT(*) FROM waitlist WHERE status = 'offered' AND offer_until IS NOT NULL") == 1
    assert count(behind, "SELECT COUNT(*) FROM users WHERE feed_token IS NOT NULL") >= len(records["team"])
    assert count(behind, "SELECT COUNT(*) FROM users WHERE weekly_email = 1") == 1
    again = app.post(LOAD, json=body(records=records, replace=True), headers=signed())
    assert again.status_code == 200 and count(behind, "SELECT COUNT(*) FROM waitlist") == 2
