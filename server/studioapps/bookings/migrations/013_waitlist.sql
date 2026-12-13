-- Bookings ·
-- server/studioapps/bookings/migrations/013_waitlist.sql
--
-- 013: waiting lists for full classes. When a place comes free, the first in line is offered it
-- until a deadline; an offered place is kept for them meanwhile. Accepting books it (holding a
-- class from their pack, for a class that needs one); declining or letting it lapse offers it to
-- the next.
--
-- Copyright (c) 2026 Gavin Melhuish
-- MIT License; see LICENSE in the project root.
-- SPDX-License-Identifier: MIT

CREATE TABLE waitlist (
    id           TEXT PRIMARY KEY,
    session_id   TEXT NOT NULL REFERENCES group_sessions (id) ON DELETE CASCADE,
    customer_id  TEXT NOT NULL REFERENCES customers (id),
    customer_tz  TEXT NOT NULL DEFAULT 'UTC',
    status       TEXT NOT NULL DEFAULT 'waiting'
                 CHECK (status IN ('waiting', 'offered', 'booked', 'declined', 'expired', 'left', 'closed')),
    via          TEXT NOT NULL CHECK (via IN ('public', 'member', 'staff')),
    token        TEXT NOT NULL UNIQUE,      -- the offer email's link
    offered_at   TEXT,
    offer_until  TEXT,
    booking_id   TEXT REFERENCES bookings (id),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE UNIQUE INDEX waitlist_once ON waitlist (session_id, customer_id) WHERE status IN ('waiting', 'offered');
CREATE INDEX waitlist_by_session ON waitlist (session_id, status, created_at);
CREATE INDEX waitlist_offers ON waitlist (offer_until) WHERE status = 'offered';
