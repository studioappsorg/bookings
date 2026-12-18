-- Bookings ·
-- server/studioapps/bookings/migrations/017_inbox.sql
--
-- 0.32.0: Inbox's calendars, behind StudioHub (inbox_link.py). What Bookings has put on each
-- person's Inbox calendar (so only changes are sent), and when people are busy there.
--
-- Copyright (c) 2026 Gavin Melhuish
-- MIT License; see LICENSE in the project root.
-- SPDX-License-Identifier: MIT

CREATE TABLE inbox_sent (
    ref         TEXT PRIMARY KEY,   -- a booking's or a class's id
    email       TEXT NOT NULL,      -- whose calendar it's on
    fingerprint TEXT NOT NULL,      -- of what was sent, so only changes go again
    sent_at     TEXT NOT NULL
);

CREATE TABLE inbox_busy (
    user_id   TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    start_utc TEXT NOT NULL,
    end_utc   TEXT NOT NULL
);
CREATE INDEX inbox_busy_by_user ON inbox_busy (user_id, start_utc);

CREATE TABLE inbox_state (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    busy_at    TEXT,                -- when busy times were last read
    wait_until TEXT,                -- Inbox wasn't there or didn't answer: not before this
    last_error TEXT NOT NULL DEFAULT ''
);
