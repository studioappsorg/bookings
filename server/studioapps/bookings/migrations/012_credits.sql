-- Bookings ·
-- server/studioapps/bookings/migrations/012_credits.sql
--
-- 012: classes that need a pack or membership. A group type can need credits from Members
-- (behind StudioHub): each place holds that many from the person's pack, and uses or returns them
-- later. Members keeps the credits; a place remembers what it did with them, and what it still
-- has to tell Members ('use' and 'return' are waiting to be sent).
--
-- Copyright (c) 2026 Gavin Melhuish
-- MIT License; see LICENSE in the project root.
-- SPDX-License-Identifier: MIT

ALTER TABLE booking_types ADD COLUMN needs_credit INTEGER NOT NULL DEFAULT 0;
ALTER TABLE booking_types ADD COLUMN credit_kind TEXT NOT NULL DEFAULT 'class';
ALTER TABLE booking_types ADD COLUMN credit_cost INTEGER NOT NULL DEFAULT 1 CHECK (credit_cost BETWEEN 1 AND 20);

ALTER TABLE bookings ADD COLUMN credit TEXT NOT NULL DEFAULT ''
    CHECK (credit IN ('', 'held', 'use', 'used', 'return', 'returned', 'waived'));
ALTER TABLE bookings ADD COLUMN credit_ref TEXT NOT NULL DEFAULT '';  -- what Members calls the hold
ALTER TABLE bookings ADD COLUMN credit_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE bookings ADD COLUMN credit_tries INTEGER NOT NULL DEFAULT 0;  -- failed tries to tell Members
CREATE INDEX bookings_by_credit ON bookings (credit) WHERE credit IN ('held', 'use', 'return');
