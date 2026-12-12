-- Schema version 3: payment methods are the cards (1 to 1). The old "cards" table and card_id column stay
-- in the file for safety but are no longer used.

ALTER TABLE payment_methods ADD COLUMN is_card   INTEGER NOT NULL DEFAULT 1;     -- shown on the Cards page
ALTER TABLE payment_methods ADD COLUMN currency  TEXT    NOT NULL DEFAULT 'CHF'; -- statement currency
ALTER TABLE payment_methods ADD COLUMN cycle_day INTEGER NOT NULL DEFAULT 1;     -- billing day (1 = calendar month)

-- Methods you had deliberately left without a card (Cash, bank transfer) are not cards.
UPDATE payment_methods SET is_card = 0 WHERE card_id IS NULL AND reviewed = 1;

-- Keep the currency and billing day you had set on the old card.
UPDATE payment_methods
SET currency  = COALESCE((SELECT k.currency  FROM cards k WHERE k.id = payment_methods.card_id), 'CHF'),
    cycle_day = COALESCE((SELECT k.cycle_day FROM cards k WHERE k.id = payment_methods.card_id), 1)
WHERE card_id IS NOT NULL;

-- Statements now belong to a payment method (the first one that pointed to the old card).
CREATE TABLE statements_v3 (
    id                INTEGER PRIMARY KEY,
    payment_method_id INTEGER NOT NULL REFERENCES payment_methods(id) ON DELETE CASCADE,
    period            TEXT    NOT NULL,
    amount            REAL    NOT NULL,
    notes             TEXT,
    UNIQUE (payment_method_id, period)
);
INSERT OR IGNORE INTO statements_v3 (id, payment_method_id, period, amount, notes)
SELECT s.id, (SELECT MIN(p.id) FROM payment_methods p WHERE p.card_id = s.card_id), s.period, s.amount, s.notes
FROM statements s
WHERE (SELECT MIN(p.id) FROM payment_methods p WHERE p.card_id = s.card_id) IS NOT NULL;
DROP TABLE statements;
ALTER TABLE statements_v3 RENAME TO statements;
