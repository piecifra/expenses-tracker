-- Schema version 10: configurable currencies.
--
-- SQLite cannot drop a CHECK constraint, so the tables that hardcoded
-- ``currency IN ('CHF', 'EUR')`` are rebuilt without it.  Every row, column
-- and index is preserved.  daily_allocation/goal_contributions are copied to
-- TEMP tables and recreated afterwards: dropping a parent table while foreign
-- keys are enabled would otherwise cascade-delete its children.
--
-- The historical fx_rates table is untouched; non-CHF/EUR pairs live in the
-- new generic fx_rates_ccy table.

CREATE TEMP TABLE _v10_daily_allocation AS
    SELECT expense_id, day, amount_chf, amount_eur FROM daily_allocation;
DROP TABLE daily_allocation;

CREATE TEMP TABLE _v10_goal_contributions AS
    SELECT id, goal_id, date, amount FROM goal_contributions;
DROP TABLE goal_contributions;

-- ---------------------------------------------------------------- expenses
CREATE TABLE expenses_v10 (
    id                INTEGER PRIMARY KEY,
    name              TEXT    NOT NULL,
    amount            REAL    NOT NULL,
    currency          TEXT    NOT NULL,
    date              TEXT    NOT NULL,       -- payment date, YYYY-MM-DD
    fx_chf_eur        REAL    NOT NULL,       -- canonical rate for this row (EUR per CHF)
    amount_chf        REAL    NOT NULL,
    amount_eur        REAL    NOT NULL,
    category_id       INTEGER NOT NULL REFERENCES categories(id),
    notes             TEXT,
    days              INTEGER,
    covers_from       TEXT,
    trip_id           INTEGER REFERENCES trips(id) ON DELETE SET NULL,
    payment_method_id INTEGER REFERENCES payment_methods(id) ON DELETE SET NULL,
    home_trip         INTEGER NOT NULL DEFAULT 0,
    client_id         TEXT UNIQUE,
    created_at        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
    updated_at        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
    country           TEXT,
    deleted_at        TEXT
);
INSERT INTO expenses_v10 (
    id, name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur,
    category_id, notes, days, covers_from, trip_id, payment_method_id,
    home_trip, client_id, created_at, updated_at, country, deleted_at
)
SELECT
    id, name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur,
    category_id, notes, days, covers_from, trip_id, payment_method_id,
    home_trip, client_id, created_at, updated_at, country, deleted_at
FROM expenses;
DROP TABLE expenses;
ALTER TABLE expenses_v10 RENAME TO expenses;
CREATE INDEX idx_expenses_date     ON expenses(date);
CREATE INDEX idx_expenses_name     ON expenses(name COLLATE NOCASE);
CREATE INDEX idx_expenses_category ON expenses(category_id);
CREATE INDEX idx_expenses_trip     ON expenses(trip_id);
CREATE INDEX idx_expenses_country  ON expenses(country);
CREATE INDEX idx_expenses_deleted_at ON expenses(deleted_at);

CREATE TABLE daily_allocation (
    expense_id INTEGER NOT NULL REFERENCES expenses(id) ON DELETE CASCADE,
    day        TEXT    NOT NULL,
    amount_chf REAL    NOT NULL,
    amount_eur REAL    NOT NULL,
    PRIMARY KEY (expense_id, day)
);
CREATE INDEX idx_alloc_day ON daily_allocation(day);
INSERT INTO daily_allocation (expense_id, day, amount_chf, amount_eur)
SELECT expense_id, day, amount_chf, amount_eur FROM _v10_daily_allocation;

-- ---------------------------------------------------------------- income
CREATE TABLE income_v10 (
    id          INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL,
    amount      REAL    NOT NULL,
    currency    TEXT    NOT NULL,
    date        TEXT    NOT NULL,
    fx_chf_eur  REAL    NOT NULL,
    amount_chf  REAL    NOT NULL,
    amount_eur  REAL    NOT NULL,
    notes       TEXT,
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
    updated_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
);
INSERT INTO income_v10 (
    id, name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur,
    notes, created_at, updated_at
)
SELECT
    id, name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur,
    notes, created_at, updated_at
FROM income;
DROP TABLE income;
ALTER TABLE income_v10 RENAME TO income;
CREATE INDEX idx_income_date ON income(date);

-- ---------------------------------------------------------------- budgets
CREATE TABLE budgets_v10 (
    category_id INTEGER PRIMARY KEY REFERENCES categories(id) ON DELETE CASCADE,
    amount      REAL NOT NULL CHECK (amount >= 0),
    currency    TEXT NOT NULL DEFAULT 'CHF'
);
INSERT INTO budgets_v10 (category_id, amount, currency)
SELECT category_id, amount, currency FROM budgets;
DROP TABLE budgets;
ALTER TABLE budgets_v10 RENAME TO budgets;

-- ---------------------------------------------------------------- goals
CREATE TABLE goals_v10 (
    id          INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL,
    target      REAL    NOT NULL CHECK (target > 0),
    currency    TEXT    NOT NULL DEFAULT 'CHF',
    target_date TEXT,
    notes       TEXT,
    archived    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
);
INSERT INTO goals_v10 (
    id, name, target, currency, target_date, notes, archived, created_at
)
SELECT id, name, target, currency, target_date, notes, archived, created_at
FROM goals;
DROP TABLE goals;
ALTER TABLE goals_v10 RENAME TO goals;

CREATE TABLE goal_contributions (
    id      INTEGER PRIMARY KEY,
    goal_id INTEGER NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    date    TEXT    NOT NULL,
    amount  REAL    NOT NULL
);
CREATE INDEX idx_goal_contrib ON goal_contributions(goal_id, date);
INSERT INTO goal_contributions (id, goal_id, date, amount)
SELECT id, goal_id, date, amount FROM _v10_goal_contributions;

-- ---------------------------------------------------------------- generic FX
CREATE TABLE fx_rates_ccy (
    date    TEXT NOT NULL,
    base    TEXT NOT NULL,
    quote   TEXT NOT NULL,
    rate    REAL NOT NULL,
    source  TEXT NOT NULL DEFAULT 'ecb',
    PRIMARY KEY (date, base, quote)
);
CREATE INDEX idx_fx_rates_ccy_pair ON fx_rates_ccy(base, quote, date);

DROP TABLE _v10_daily_allocation;
DROP TABLE _v10_goal_contributions;
