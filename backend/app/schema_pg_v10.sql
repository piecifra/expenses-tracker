-- PostgreSQL schema version 10: configurable currencies.
--
-- PostgreSQL can drop a CHECK constraint in place, so unlike SQLite the
-- tables keep their rows, identity sequences and indexes untouched.  The
-- historical fx_rates table is not modified; non-CHF/EUR pairs live in the
-- generic fx_rates_ccy table.

ALTER TABLE expenses DROP CONSTRAINT IF EXISTS expenses_currency_check;
ALTER TABLE income   DROP CONSTRAINT IF EXISTS income_currency_check;
ALTER TABLE goals    DROP CONSTRAINT IF EXISTS goals_currency_check;
ALTER TABLE budgets  DROP CONSTRAINT IF EXISTS budgets_currency_check;

CREATE TABLE fx_rates_ccy (
    date    TEXT NOT NULL,
    base    TEXT NOT NULL,
    quote   TEXT NOT NULL,
    rate    DOUBLE PRECISION NOT NULL,
    source  TEXT NOT NULL DEFAULT 'ecb',
    PRIMARY KEY (date, base, quote)
);
CREATE INDEX idx_fx_rates_ccy_pair ON fx_rates_ccy(base, quote, date);
