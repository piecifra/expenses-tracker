-- Schema version 7: cashback rate per payment method (percent of what you pay with it).
ALTER TABLE payment_methods ADD COLUMN cashback_pct REAL NOT NULL DEFAULT 0;
