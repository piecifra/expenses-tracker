-- Schema version 9: soft-delete expenses and an audit trail.
-- The audit table has no foreign key so history survives permanent deletion of
-- the expense it describes.  JSON snapshots keep every column, including the
-- offline client_id, so a restore can be verified and understood later.

ALTER TABLE expenses ADD COLUMN deleted_at TEXT;
CREATE INDEX idx_expenses_deleted_at ON expenses(deleted_at);

CREATE TABLE audit_log (
    id          INTEGER PRIMARY KEY,
    entity_type TEXT    NOT NULL,
    entity_id   INTEGER NOT NULL,
    action      TEXT    NOT NULL CHECK (action IN ('create', 'update', 'delete', 'restore')),
    old_json    TEXT,
    new_json    TEXT,
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
);
CREATE INDEX idx_audit_entity ON audit_log(entity_type, entity_id, id);

-- SQLite may reuse MAX(id)+1 after the highest expense is permanently deleted.
-- A tiny high-water table (advanced by app.audit.next_expense_id) keeps ids
-- unique for the lifetime of the database, so a new expense never inherits an
-- old expense's audit history.  PostgreSQL uses the same table for parity and
-- dbcopy; its identity sequence would also prevent reuse on its own.
CREATE TABLE expense_id_seq (
    name    TEXT PRIMARY KEY,
    next_id INTEGER NOT NULL
);