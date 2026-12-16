-- Trading rules the user creates. A scope is all, live, paper or one account's key.
CREATE TABLE trading_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,  -- rule numbers are never reused
    scope TEXT NOT NULL CHECK (length(trim(scope)) > 0),
    metric TEXT NOT NULL,
    params TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('warn', 'ask')),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    created_at TEXT NOT NULL,
    set_at TEXT NOT NULL
);
