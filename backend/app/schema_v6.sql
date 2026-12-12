-- Schema version 6: "hometown visit" belongs to the trip; its expenses inherit it.
ALTER TABLE trips ADD COLUMN hometown INTEGER NOT NULL DEFAULT 0;
UPDATE trips SET hometown = 1 WHERE id IN (SELECT trip_id FROM expenses WHERE home_trip = 1 AND trip_id IS NOT NULL);
UPDATE expenses SET home_trip = 1 WHERE trip_id IN (SELECT id FROM trips WHERE hometown = 1);
