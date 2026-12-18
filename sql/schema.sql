-- SQLite schema for nbc-mvp. Idempotent: safe to run on every start.

-- Raw inputs, loaded from CSV for inspection and ad-hoc SQL.
CREATE TABLE IF NOT EXISTS accounts (
    account_id       TEXT PRIMARY KEY,
    owner_id         TEXT NOT NULL,
    arr              REAL,
    days_to_renewal  INTEGER,
    usage_score      REAL CHECK (usage_score IS NULL OR usage_score BETWEEN 0 AND 100),
    active_users     INTEGER,
    seats_purchased  INTEGER,
    region           TEXT
);

CREATE TABLE IF NOT EXISTS signals (
    account_id   TEXT NOT NULL,
    signal_name  TEXT NOT NULL,
    value        TEXT,            -- stored raw; parsed by kind at scoring time
    PRIMARY KEY (account_id, signal_name)
);

-- Owner feedback. Any row for an account excludes it from future digests.
CREATE TABLE IF NOT EXISTS feedback (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  TEXT NOT NULL,
    owner_id    TEXT NOT NULL,
    action      TEXT NOT NULL CHECK (action IN ('taken', 'not_applicable')),
    note        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL      -- ISO-8601 UTC
);

CREATE INDEX IF NOT EXISTS idx_feedback_account ON feedback (account_id);

-- Accounts excluded from all owners' digests (exclusion is per account).
CREATE VIEW IF NOT EXISTS v_excluded_accounts AS
SELECT DISTINCT account_id FROM feedback;

-- Derived seat utilization in percent, capped at 100; 0 when no seats.
CREATE VIEW IF NOT EXISTS v_account_features AS
SELECT
    account_id,
    owner_id,
    arr,
    days_to_renewal,
    usage_score,
    CASE
        WHEN seats_purchased IS NULL OR seats_purchased <= 0 OR active_users IS NULL THEN 0.0
        ELSE MIN(100.0, 100.0 * active_users / seats_purchased)
    END AS seat_utilization
FROM accounts;

-- ---------------------------------------------------------------------------
-- v2: per-product suggestions, suggestion lifecycle and a settings table.
-- ---------------------------------------------------------------------------

-- Per-product usage (one account can own several products).
CREATE TABLE IF NOT EXISTS products (
    account_id       TEXT NOT NULL,
    product          TEXT NOT NULL,
    seats_purchased  INTEGER,
    active_users     INTEGER,
    usage_score      REAL,
    observed_on      TEXT,            -- ISO date the usage snapshot was taken
    PRIMARY KEY (account_id, product)
);

-- Settings: policy lives in tables, so it can change without a code change.
CREATE TABLE IF NOT EXISTS settings (
    key    TEXT PRIMARY KEY,
    value  TEXT                       -- JSON-encoded scalar
);

CREATE TABLE IF NOT EXISTS setting_signals (
    signal_name  TEXT PRIMARY KEY,
    kind         TEXT NOT NULL CHECK (kind IN ('bool', 'money', 'percent', 'renewal'))
);

CREATE TABLE IF NOT EXISTS setting_offer_types (
    opportunity_type  TEXT PRIMARY KEY,
    gate              TEXT             -- bool signal; NULL = ungated
);

CREATE TABLE IF NOT EXISTS setting_rules (
    opportunity_type  TEXT NOT NULL,
    signal_name       TEXT NOT NULL,
    weight            REAL NOT NULL,
    enabled           INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (opportunity_type, signal_name)
);

-- Every suggestion ever shown. suggestion_id = account_id:product:opportunity_type.
-- owner_id is refreshed from the account owner on every run (automatic ownership).
CREATE TABLE IF NOT EXISTS suggestions (
    suggestion_id     TEXT PRIMARY KEY,
    account_id        TEXT NOT NULL,
    product           TEXT NOT NULL,
    opportunity_type  TEXT NOT NULL,
    owner_id          TEXT NOT NULL,
    first_shown       TEXT NOT NULL,   -- ISO date
    last_shown        TEXT NOT NULL,   -- ISO date
    last_score        REAL NOT NULL
);

-- Rep actions on suggestions. The latest accept/snooze/decline decides visibility;
-- feedback rows never hide anything.
CREATE TABLE IF NOT EXISTS suggestion_actions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    suggestion_id   TEXT NOT NULL,
    owner_id        TEXT NOT NULL,
    action          TEXT NOT NULL CHECK (action IN ('accept', 'snooze', 'decline', 'feedback')),
    acted_on        TEXT NOT NULL,     -- ISO date
    deal_id         TEXT,              -- required for accept
    snooze_until    TEXT,              -- required for snooze (ISO date)
    reason          TEXT,              -- required for decline
    note            TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_actions_suggestion ON suggestion_actions (suggestion_id);
