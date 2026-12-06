-- Apply once to the pilot database, before deploying the new Worker.
-- NULL for previously approved users preserves their existing access.
ALTER TABLE pilot_member ADD COLUMN access_until INTEGER;
ALTER TABLE pilot_member ADD COLUMN access_event INTEGER;
