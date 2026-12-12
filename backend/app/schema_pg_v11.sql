-- PostgreSQL schema version 11: unavailable exchange rates.
--
-- Keep the original amount/currency and allow the canonical conversion to be
-- NULL (conversion pending).  PostgreSQL can drop NOT NULL in place.

ALTER TABLE expenses ALTER COLUMN fx_chf_eur DROP NOT NULL;
ALTER TABLE expenses ALTER COLUMN amount_chf DROP NOT NULL;
ALTER TABLE expenses ALTER COLUMN amount_eur DROP NOT NULL;

ALTER TABLE income ALTER COLUMN fx_chf_eur DROP NOT NULL;
ALTER TABLE income ALTER COLUMN amount_chf DROP NOT NULL;
ALTER TABLE income ALTER COLUMN amount_eur DROP NOT NULL;

ALTER TABLE daily_allocation ALTER COLUMN amount_chf DROP NOT NULL;
ALTER TABLE daily_allocation ALTER COLUMN amount_eur DROP NOT NULL;