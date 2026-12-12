"""Fuel database schema entries (immutable).

These are the original ``gas.SCHEMA`` strings, moved into the DB layer so the
application has no SQLite-specific SQL outside the DB/migration package.
"""
from __future__ import annotations

SCHEMA = [
    """
    CREATE TABLE fillups (
        id              INTEGER PRIMARY KEY,
        date            TEXT    NOT NULL,          -- YYYY-MM-DD
        odometer        REAL    NOT NULL,          -- km shown on the car
        liters          REAL    NOT NULL CHECK (liters > 0),
        price_per_liter REAL    NOT NULL CHECK (price_per_liter > 0),
        total_price     REAL    NOT NULL CHECK (total_price > 0),
        currency        TEXT    NOT NULL CHECK (currency IN ('CHF', 'EUR')),
        full_tank       INTEGER NOT NULL DEFAULT 1,
        fx_chf_eur      REAL    NOT NULL,
        total_chf       REAL    NOT NULL,
        total_eur       REAL    NOT NULL,
        notes           TEXT,
        created_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
    );
    CREATE INDEX idx_fillups_odometer ON fillups(odometer);
    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
    """,
    # v2: how full the tank is after a partial fill (0-1); NULL = full tank, or not known for a partial fill.
    "ALTER TABLE fillups ADD COLUMN level_after REAL;",
    # v3: configurable currencies.  SQLite cannot drop the old CHF/EUR CHECK,
    # so rebuild the table; every row and index is preserved.
    """
    CREATE TABLE fillups_v3 (
        id              INTEGER PRIMARY KEY,
        date            TEXT    NOT NULL,
        odometer        REAL    NOT NULL,
        liters          REAL    NOT NULL CHECK (liters > 0),
        price_per_liter REAL    NOT NULL CHECK (price_per_liter > 0),
        total_price     REAL    NOT NULL CHECK (total_price > 0),
        currency        TEXT    NOT NULL,
        full_tank       INTEGER NOT NULL DEFAULT 1,
        fx_chf_eur      REAL    NOT NULL,
        total_chf       REAL    NOT NULL,
        total_eur       REAL    NOT NULL,
        notes           TEXT,
        created_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
        level_after     REAL
    );
    INSERT INTO fillups_v3 (
        id, date, odometer, liters, price_per_liter, total_price, currency,
        full_tank, fx_chf_eur, total_chf, total_eur, notes, created_at, level_after
    )
    SELECT
        id, date, odometer, liters, price_per_liter, total_price, currency,
        full_tank, fx_chf_eur, total_chf, total_eur, notes, created_at, level_after
    FROM fillups;
    DROP TABLE fillups;
    ALTER TABLE fillups_v3 RENAME TO fillups;
    CREATE INDEX idx_fillups_odometer ON fillups(odometer);
    """,
    # v4: an unavailable generic exchange rate leaves the canonical amounts
    # NULL while the original amount/currency and the fill-up stay visible.
    """
    CREATE TABLE fillups_v4 (
        id              INTEGER PRIMARY KEY,
        date            TEXT    NOT NULL,
        odometer        REAL    NOT NULL,
        liters          REAL    NOT NULL CHECK (liters > 0),
        price_per_liter REAL    NOT NULL CHECK (price_per_liter > 0),
        total_price     REAL    NOT NULL CHECK (total_price > 0),
        currency        TEXT    NOT NULL,
        full_tank       INTEGER NOT NULL DEFAULT 1,
        fx_chf_eur      REAL,
        total_chf       REAL,
        total_eur       REAL,
        notes           TEXT,
        created_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')),
        level_after     REAL
    );
    INSERT INTO fillups_v4 (
        id, date, odometer, liters, price_per_liter, total_price, currency,
        full_tank, fx_chf_eur, total_chf, total_eur, notes, created_at, level_after
    )
    SELECT
        id, date, odometer, liters, price_per_liter, total_price, currency,
        full_tank, fx_chf_eur, total_chf, total_eur, notes, created_at, level_after
    FROM fillups;
    DROP TABLE fillups;
    ALTER TABLE fillups_v4 RENAME TO fillups;
    CREATE INDEX idx_fillups_odometer ON fillups(odometer);
    """,
]