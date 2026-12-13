"""
Bookings ·
server/studioapps/bookings/people.py

People who log in:

password hashing, sessions and login throttling.

Passwords are hashed with scrypt (Python's standard library), with a random salt
and parameters stored alongside so they can be raised later without breaking old
hashes. Session tokens are random; the database keeps only their SHA-256, so a
copy of the database can't be used to log in.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .db import now
from .ids import new_id

SESSION_COOKIE = "tk_session"
SESSION_LIFETIME = timedelta(days=30)
_SEEN_RESOLUTION = timedelta(minutes=5)

# scrypt cost: 2^16 * 8 * 128 bytes = 64 MiB per hash, comfortable on a small VPS.
_N, _R, _P = 2**16, 8, 1
MIN_PASSWORD_LENGTH = 10


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=128 * 1024 * 1024, dklen=32)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def check_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, expected = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            maxmem=256 * 1024 * 1024,
            dklen=32,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, base64.b64decode(expected))


# A real hash to compare against when the email is unknown, so a login attempt
# takes the same time whether or not the account exists.
_DUMMY_HASH = hash_password(secrets.token_hex(8))


def password_problem(password: str, email: str = "") -> str | None:
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Use at least {MIN_PASSWORD_LENGTH} characters."
    if email and password.strip().lower() == email.strip().lower():
        return "Don't use your email address as your password."
    return None


# ---------------------------------------------------------------------------
# Users

NO_LOCAL_PASSWORD = "!studio"
"""People who sign in with Studio Apps (StudioHub) have no password here, so this never matches."""

_SLUG = re.compile(r"[^a-z0-9]+")


def user_count(conn: sqlite3.Connection) -> int:
    count: int = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    return count


def slugify(text: str) -> str:
    return _SLUG.sub("-", text.lower()).strip("-")[:40].strip("-")


def free_slug(
    conn: sqlite3.Connection, wanted: str, table: str = "users", scope: str = "", args: tuple[Any, ...] = ()
) -> str:
    """`wanted` made address-safe, with -2, -3 ... added if it's taken."""
    base = slugify(wanted) or "me"
    candidate, n = base, 1
    while conn.execute(f"SELECT 1 FROM {table} WHERE slug = ?{scope}", (candidate, *args)).fetchone():
        n += 1
        candidate = f"{base}-{n}"
    return candidate


ROLES = ("owner", "manager", "user")
"""Owner; Manager (runs everyone's bookings, classes and customers, but not settings or the team);
Team member. Stored as `role` ('owner' or 'user') plus `manages` (migration 011)."""


def role_sql(table: str = "") -> str:
    """The effective role in SQL, for a users row (aliased `table`)."""
    t = f"{table}." if table else ""
    return f"CASE WHEN {t}manages = 1 AND {t}role = 'user' THEN 'manager' ELSE {t}role END"


def stored(role: str) -> tuple[str, int]:
    """(role, manages) as kept in the users table."""
    if role == "owner":
        return "owner", 0
    return "user", 1 if role == "manager" else 0


def role_of(row: sqlite3.Row) -> str:
    keys = row.keys()
    if row["role"] == "user" and "manages" in keys and row["manages"]:
        return "manager"
    return str(row["role"])


def set_role(conn: sqlite3.Connection, user_id: str, role: str) -> None:
    kept, manages = stored(role)
    conn.execute("UPDATE users SET role = ?, manages = ? WHERE id = ?", (kept, manages, user_id))


def create_user(
    conn: sqlite3.Connection,
    *,
    email: str,
    name: str,
    password: str | None,
    role: str = "user",
    time_zone: str = "UTC",
    signs_in_with: str = "password",
) -> str:
    user_id = new_id("user")
    slug = free_slug(conn, name or email.split("@")[0])
    kept, manages = stored(role)
    conn.execute(
        "INSERT INTO users (id, email, name, password_hash, role, manages, slug, time_zone, signs_in_with,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            user_id,
            email,
            name,
            hash_password(password) if password else NO_LOCAL_PASSWORD,
            kept,
            manages,
            slug,
            time_zone,
            signs_in_with,
            now(),
        ),
    )
    from .availability import create_default_schedule

    create_default_schedule(conn, user_id)
    return user_id


def public_user(row: sqlite3.Row) -> dict[str, Any]:
    user = {
        k: row[k]
        for k in (
            "id",
            "email",
            "name",
            "role",
            "slug",
            "time_zone",
            "signs_in_with",
            "created_at",
            "last_login_at",
        )
    }
    user["role"] = role_of(row)
    user["two_factor"] = bool(row["two_factor"])
    user["active"] = bool(row["active"])
    keys = row.keys()
    user["class_emails"] = bool(row["class_emails"]) if "class_emails" in keys else True
    user["weekly_email"] = bool(row["weekly_email"]) if "weekly_email" in keys else False
    return user


def authenticate_password(conn: sqlite3.Connection, email: str, password: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM users WHERE email = ? AND active = 1", (email,)).fetchone()
    if row is None:
        check_password(password, _DUMMY_HASH)
        return None
    return row if check_password(password, row["password_hash"]) else None


# ---------------------------------------------------------------------------
# Sessions


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass(frozen=True, slots=True)
class Session:
    user_id: str
    name: str
    email: str
    csrf_token: str
    role: str


def start_session(conn: sqlite3.Connection, user_id: str) -> str:
    """Create a session and return the cookie value."""
    token = secrets.token_urlsafe(32)
    moment = datetime.now(UTC)
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (_iso(moment),))
    conn.execute(
        "INSERT INTO sessions (token_hash, user_id, csrf_token, created_at, expires_at, last_seen_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            token_hash(token),
            user_id,
            secrets.token_urlsafe(24),
            _iso(moment),
            _iso(moment + SESSION_LIFETIME),
            _iso(moment),
        ),
    )
    conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (_iso(moment), user_id))
    return token


def load_session(conn: sqlite3.Connection, token: str) -> Session | None:
    """The session for a cookie value, extending it while it's in use."""
    row = conn.execute(
        "SELECT s.token_hash, s.csrf_token, s.expires_at, s.last_seen_at, u.id, u.name, u.email, u.role, u.manages"
        " FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ? AND u.active = 1",
        (token_hash(token),),
    ).fetchone()
    moment = datetime.now(UTC)
    if row is None or datetime.fromisoformat(row["expires_at"]) < moment:
        return None
    if datetime.fromisoformat(row["last_seen_at"]) < moment - _SEEN_RESOLUTION:
        conn.execute(
            "UPDATE sessions SET last_seen_at = ?, expires_at = ? WHERE token_hash = ?",
            (_iso(moment), _iso(moment + SESSION_LIFETIME), row["token_hash"]),
        )
    return Session(
        user_id=row["id"],
        name=row["name"],
        email=row["email"],
        csrf_token=row["csrf_token"],
        role=role_of(row),
    )


def end_session(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))


def end_other_sessions(conn: sqlite3.Connection, user_id: str, keep_token: str | None) -> None:
    conn.execute(
        "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
        (user_id, token_hash(keep_token) if keep_token else ""),
    )


# ---------------------------------------------------------------------------
# Password resets ("Forgot your password?")

RESET_LIFETIME = timedelta(hours=1)
RESET_GAP = timedelta(minutes=1)
"""At most one reset email a minute per account, so the form can't be used to flood an inbox."""


def start_reset(conn: sqlite3.Connection, user_id: str) -> str | None:
    """A new reset token for the account (only its hash is kept), or None if one was made in the
    last minute."""
    moment = datetime.now(UTC)
    recent = conn.execute(
        "SELECT 1 FROM password_resets WHERE user_id = ? AND created_at > ?",
        (user_id, _iso(moment - RESET_GAP)),
    ).fetchone()
    if recent:
        return None
    conn.execute("DELETE FROM password_resets WHERE expires_at < ?", (_iso(moment),))
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO password_resets (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
        (token_hash(token), user_id, _iso(moment), _iso(moment + RESET_LIFETIME)),
    )
    return token


def reset_user(conn: sqlite3.Connection, token: str) -> sqlite3.Row | None:
    """The account a reset token is for, while it's unused and in date."""
    row: sqlite3.Row | None = conn.execute(
        "SELECT users.id, users.email FROM password_resets JOIN users ON users.id = password_resets.user_id"
        " WHERE token_hash = ? AND used_at IS NULL AND expires_at > ? AND users.signs_in_with = 'password'",
        (token_hash(token), _iso(datetime.now(UTC))),
    ).fetchone()
    return row


def finish_reset(conn: sqlite3.Connection, token: str, user_id: str, password: str) -> None:
    """Set the new password, use up every reset link for the account, and log it out everywhere."""
    conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), user_id))
    conn.execute(
        "UPDATE password_resets SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
        (_iso(datetime.now(UTC)), user_id),
    )
    end_other_sessions(conn, user_id, None)


# ---------------------------------------------------------------------------
# Login throttling


class LoginThrottle:
    """At most `limit` failed logins per email address (and per client address)
    within `window`. In memory: one process serves the whole install."""

    def __init__(self, limit: int = 10, window: timedelta = timedelta(minutes=15)) -> None:
        self.limit = limit
        self.window = window.total_seconds()
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, moment: float) -> list[float]:
        recent = [t for t in self._failures.get(key, []) if moment - t < self.window]
        self._failures[key] = recent
        return recent

    def blocked(self, *keys: str) -> bool:
        moment = time.monotonic()
        with self._lock:
            return any(len(self._recent(k, moment)) >= self.limit for k in keys)

    def failed(self, *keys: str) -> None:
        moment = time.monotonic()
        with self._lock:
            for key in keys:
                self._recent(key, moment).append(moment)

    def succeeded(self, email_key: str) -> None:
        with self._lock:
            self._failures.pop(email_key, None)
