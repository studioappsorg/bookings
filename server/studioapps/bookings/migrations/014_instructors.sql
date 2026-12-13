-- Bookings ·
-- server/studioapps/bookings/migrations/014_instructors.sql
--
-- 014: keeping instructors told. Each person on the team can be emailed when a class of theirs
-- changes (cover, a new time, cancelled), and, if they like, a weekly email of next week's classes.
--
-- Copyright (c) 2026 Gavin Melhuish
-- MIT License; see LICENSE in the project root.
-- SPDX-License-Identifier: MIT

ALTER TABLE users ADD COLUMN class_emails INTEGER NOT NULL DEFAULT 1 CHECK (class_emails IN (0, 1));
ALTER TABLE users ADD COLUMN weekly_email INTEGER NOT NULL DEFAULT 0 CHECK (weekly_email IN (0, 1));
ALTER TABLE users ADD COLUMN weekly_sent TEXT;  -- the Monday of the last week emailed
