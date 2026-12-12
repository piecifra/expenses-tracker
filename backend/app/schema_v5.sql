-- Schema version 5: country of each expense, savings goals, dismissed alerts.

ALTER TABLE expenses ADD COLUMN country TEXT;   -- 'CH', 'FR', 'IT', other code, or NULL (unknown)

-- Best guess for existing rows (fix with bulk edit if needed): hometown trips are Italy; everyday payments
-- in CHF are Switzerland and in EUR are France (cross-border shopping). Trips stay unknown.
UPDATE expenses SET country = 'IT' WHERE home_trip = 1;
UPDATE expenses SET country = 'CH' WHERE country IS NULL AND trip_id IS NULL AND currency = 'CHF';
UPDATE expenses SET country = 'FR' WHERE country IS NULL AND trip_id IS NULL AND currency = 'EUR';
CREATE INDEX idx_expenses_country ON expenses(country);

CREATE TABLE goals (
    id          INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL,
    target      REAL    NOT NULL CHECK (target > 0),
    currency    TEXT    NOT NULL DEFAULT 'CHF' CHECK (currency IN ('CHF', 'EUR')),
    target_date TEXT,                         -- optional deadline
    notes       TEXT,
    archived    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
);

CREATE TABLE goal_contributions (
    id      INTEGER PRIMARY KEY,
    goal_id INTEGER NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    date    TEXT    NOT NULL,
    amount  REAL    NOT NULL                  -- in the goal's currency; negative = taken out
);
CREATE INDEX idx_goal_contrib ON goal_contributions(goal_id, date);
