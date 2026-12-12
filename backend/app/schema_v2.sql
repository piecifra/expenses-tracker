-- Schema version 2: budgets, fixed-cost rules, card statements, income.

-- Monthly budget per category (the overall monthly budget lives in settings, key 'budget_total').
CREATE TABLE budgets (
    category_id INTEGER PRIMARY KEY REFERENCES categories(id) ON DELETE CASCADE,
    amount      REAL NOT NULL CHECK (amount >= 0),
    currency    TEXT NOT NULL DEFAULT 'CHF' CHECK (currency IN ('CHF', 'EUR'))
);

-- Your corrections to the automatic fixed-cost detection (per shop name).
CREATE TABLE shop_rules (
    name  TEXT PRIMARY KEY COLLATE NOCASE,
    fixed INTEGER NOT NULL                 -- 1 = always fixed, 0 = never fixed
);

-- Card currency and billing cycle (statement for month M covers day cycle_day of M-1 to cycle_day-1 of M).
ALTER TABLE cards ADD COLUMN currency  TEXT    NOT NULL DEFAULT 'CHF';
ALTER TABLE cards ADD COLUMN cycle_day INTEGER NOT NULL DEFAULT 1;

-- Statement totals typed in from the card issuer, to compare with what was recorded.
CREATE TABLE statements (
    id      INTEGER PRIMARY KEY,
    card_id INTEGER NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    period  TEXT    NOT NULL,              -- YYYY-MM
    amount  REAL    NOT NULL,
    notes   TEXT,
    UNIQUE (card_id, period)
);

CREATE TABLE income (
    id          INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL,          -- e.g. Salary
    amount      REAL    NOT NULL,
    currency    TEXT    NOT NULL CHECK (currency IN ('CHF', 'EUR')),
    date        TEXT    NOT NULL,
    fx_chf_eur  REAL    NOT NULL,
    amount_chf  REAL    NOT NULL,
    amount_eur  REAL    NOT NULL,
    notes       TEXT,
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
    updated_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
);
CREATE INDEX idx_income_date ON income(date);
