-- Schema version 11: unavailable exchange rates.
--
-- A generic currency can be recorded even when no rate to CHF exists.  The
-- original amount/currency stay on the row; NULL canonical amounts are the
-- explicit "conversion pending" marker.  SQLite cannot drop NOT NULL, so the
-- affected tables are rebuilt exactly as in v10.  daily_allocation is copied
-- to a TEMP table first because it references expenses with ON DELETE
-- CASCADE; every row, index and foreign key is preserved.

CREATE TEMP TABLE _v11_daily_allocation AS
    SELECT expense_id, day, amount_chf, amount_eur FROM daily_allocation;
DROP TABLE daily_allocation;

-- ---------------------------------------------------------------- expenses
CREATE TABLE expenses_v11 (
    id                INTEGER PRIMARY KEY,
    name              TEXT    NOT NULL,
    amount            REAL    NOT NULL,
    currency          TEXT    NOT NULL,
    date              TEXT    NOT NULL,       -- payment date, YYYY-MM-DD
    fx_chf_eur        REAL,                   -- canonical rate (EUR per CHF), NULL = unavailable
    amount_chf        REAL,                   -- NULL = conversion unavailable
    amount_eur        REAL,                   -- NULL = conversion unavailable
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
INSERT INTO expenses_v11 (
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
ALTER TABLE expenses_v11 RENAME TO expenses;
CREATE INDEX idx_expenses_date     ON expenses(date);
CREATE INDEX idx_expenses_name     ON expenses(name COLLATE NOCASE);
CREATE INDEX idx_expenses_category ON expenses(category_id);
CREATE INDEX idx_expenses_trip     ON expenses(trip_id);
CREATE INDEX idx_expenses_country  ON expenses(country);
CREATE INDEX idx_expenses_deleted_at ON expenses(deleted_at);

-- ---------------------------------------------------------------- income
CREATE TABLE income_v11 (
    id          INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL,
    amount      REAL    NOT NULL,
    currency    TEXT    NOT NULL,
    date        TEXT    NOT NULL,
    fx_chf_eur  REAL,
    amount_chf  REAL,
    amount_eur  REAL,
    notes       TEXT,
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
    updated_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
);
INSERT INTO income_v11 (
    id, name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur,
    notes, created_at, updated_at
)
SELECT
    id, name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur,
    notes, created_at, updated_at
FROM income;
DROP TABLE income;
ALTER TABLE income_v11 RENAME TO income;
CREATE INDEX idx_income_date ON income(date);

-- ------------------------------------------------------- daily allocation
CREATE TABLE daily_allocation (
    expense_id INTEGER NOT NULL REFERENCES expenses(id) ON DELETE CASCADE,
    day        TEXT    NOT NULL,
    amount_chf REAL,
    amount_eur REAL,
    PRIMARY KEY (expense_id, day)
);
CREATE INDEX idx_alloc_day ON daily_allocation(day);
INSERT INTO daily_allocation (expense_id, day, amount_chf, amount_eur)
SELECT expense_id, day, amount_chf, amount_eur FROM _v11_daily_allocation;

DROP TABLE _v11_daily_allocation;