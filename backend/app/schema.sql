-- Schema version 1. Applied by app/db.py when PRAGMA user_version = 0.

CREATE TABLE categories (
    id          INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    color       TEXT    NOT NULL DEFAULT '#8884d8',
    essential   INTEGER NOT NULL DEFAULT 0,   -- counts as "essential" spend
    is_travel   INTEGER NOT NULL DEFAULT 0,   -- excluded by the "excl. Travel" filter
    is_rent     INTEGER NOT NULL DEFAULT 0,   -- excluded from Top shops / Pareto, counted once in projections
    sort        INTEGER NOT NULL DEFAULT 0,
    archived    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE cards (
    id       INTEGER PRIMARY KEY,
    name     TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    sort     INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0
);

-- How you paid. Each payment method can roll up into one card (NULL = not tracked as a card, e.g. Cash).
CREATE TABLE payment_methods (
    id       INTEGER PRIMARY KEY,
    name     TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    card_id  INTEGER REFERENCES cards(id) ON DELETE SET NULL,
    reviewed INTEGER NOT NULL DEFAULT 1,      -- 0 = created automatically, mapping not confirmed yet
    sort     INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE trips (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    country    TEXT,
    start_date TEXT,                          -- optional, YYYY-MM-DD
    end_date   TEXT,
    notes      TEXT
);

-- CHF -> EUR rate (EUR per 1 CHF), one row per calendar date.
CREATE TABLE fx_rates (
    date    TEXT PRIMARY KEY,                 -- YYYY-MM-DD
    chf_eur REAL NOT NULL,
    source  TEXT NOT NULL DEFAULT 'ecb'
);

CREATE TABLE expenses (
    id                INTEGER PRIMARY KEY,
    name              TEXT    NOT NULL,
    amount            REAL    NOT NULL,
    currency          TEXT    NOT NULL CHECK (currency IN ('CHF', 'EUR')),
    date              TEXT    NOT NULL,       -- payment date, YYYY-MM-DD
    fx_chf_eur        REAL    NOT NULL,       -- rate used for this row (EUR per CHF)
    amount_chf        REAL    NOT NULL,
    amount_eur        REAL    NOT NULL,
    category_id       INTEGER NOT NULL REFERENCES categories(id),
    notes             TEXT,
    days              INTEGER,                -- spread the cost over N days (NULL = 1)
    covers_from       TEXT,                   -- first covered day (NULL = payment date)
    trip_id           INTEGER REFERENCES trips(id) ON DELETE SET NULL,
    payment_method_id INTEGER REFERENCES payment_methods(id) ON DELETE SET NULL,
    in_italy          INTEGER NOT NULL DEFAULT 0,
    client_id         TEXT UNIQUE,            -- idempotency key for offline sync
    created_at        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
    updated_at        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
);
CREATE INDEX idx_expenses_date     ON expenses(date);
CREATE INDEX idx_expenses_name     ON expenses(name COLLATE NOCASE);
CREATE INDEX idx_expenses_category ON expenses(category_id);
CREATE INDEX idx_expenses_trip     ON expenses(trip_id);

-- Derived data: each expense spread over the days it covers. Rebuilt whenever an expense changes.
CREATE TABLE daily_allocation (
    expense_id INTEGER NOT NULL REFERENCES expenses(id) ON DELETE CASCADE,
    day        TEXT    NOT NULL,
    amount_chf REAL    NOT NULL,
    amount_eur REAL    NOT NULL,
    PRIMARY KEY (expense_id, day)
);
CREATE INDEX idx_alloc_day ON daily_allocation(day);

CREATE TABLE settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
