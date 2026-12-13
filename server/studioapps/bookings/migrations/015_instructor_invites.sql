-- Bookings ·
-- server/studioapps/bookings/migrations/015_instructor_invites.sql
--
-- 015: instructors added from the Instructors page. Behind StudioHub, one who may sign in is
-- invited by the hub (its people API); until they accept, `invited_at` says when we asked.
--
-- Copyright (c) 2026 Gavin Melhuish
-- MIT License; see LICENSE in the project root.
-- SPDX-License-Identifier: MIT

ALTER TABLE users ADD COLUMN invited_at TEXT;
