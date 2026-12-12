-- Bookings ·
-- server/studioapps/bookings/migrations/011_managers.sql
--
-- 011: managers. A team member with `manages` set is a Manager: they see and run everyone's
-- bookings, classes and customers, as the owner does, but don't change the app's settings or the
-- team. Kept beside `role` (still 'owner' or 'user') so the role's check stays as it is; the
-- effective role is people.ROLE_SQL. Whether the rest of the team see everyone's calendar is the
-- organisation setting `team_calendar`.
--
-- Copyright (c) 2026 Gavin Melhuish
-- MIT License; see LICENSE in the project root.
-- SPDX-License-Identifier: MIT

ALTER TABLE users ADD COLUMN manages INTEGER NOT NULL DEFAULT 0 CHECK (manages IN (0, 1));
