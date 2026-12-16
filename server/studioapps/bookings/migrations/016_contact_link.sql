-- 0.29.0: StudioHub's Contact app's id for each customer, once the hub says (people.link, F10).
-- Bookings still matches by email without it.
ALTER TABLE customers ADD COLUMN hub_contact_id TEXT NOT NULL DEFAULT '';
