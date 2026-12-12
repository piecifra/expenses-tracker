-- PostgreSQL fuel schema version 3: configurable currencies.
-- The CHECK constraint can be dropped in place; rows and indexes stay.

ALTER TABLE fillups DROP CONSTRAINT IF EXISTS fillups_currency_check;
