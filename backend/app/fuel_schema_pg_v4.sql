-- PostgreSQL fuel schema version 4: unavailable exchange rates.
-- Keep the original fill-up and allow canonical conversions to be NULL.

ALTER TABLE fillups ALTER COLUMN fx_chf_eur DROP NOT NULL;
ALTER TABLE fillups ALTER COLUMN total_chf DROP NOT NULL;
ALTER TABLE fillups ALTER COLUMN total_eur DROP NOT NULL;