"""SQLite storage: connection handling and schema.

The schema is created with ``CREATE TABLE IF NOT EXISTS`` and carries headroom
(flexible JSON columns, an append-only decision log) so later evolution rarely
needs a destructive migration. This module knows nothing about scoring or the web.
"""
from __future__ import annotations

import sqlite3

from .config import DATA_DIR, DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    title                TEXT    NOT NULL DEFAULT '',
    address              TEXT    NOT NULL DEFAULT '',
    neighborhood         TEXT    NOT NULL DEFAULT '',
    unit_type            TEXT    NOT NULL DEFAULT '',
    bedrooms             REAL    NOT NULL DEFAULT 0,
    sqft                 INTEGER,
    rent                 REAL    NOT NULL DEFAULT 0,
    is_no_fee            INTEGER NOT NULL DEFAULT 1,
    tenant_broker_fee    REAL    NOT NULL DEFAULT 0,
    tenant_hired_broker  INTEGER NOT NULL DEFAULT 0,
    is_rent_stabilized   INTEGER NOT NULL DEFAULT 0,
    floor                INTEGER,
    walkup_or_elevator   TEXT    NOT NULL DEFAULT 'unknown',
    laundry              TEXT    NOT NULL DEFAULT 'unknown',
    nearest_subway       TEXT    NOT NULL DEFAULT '',
    subway_lines         TEXT    NOT NULL DEFAULT '',
    security_deposit     REAL    NOT NULL DEFAULT 0,
    application_fee      REAL    NOT NULL DEFAULT 0,
    utilities_included   TEXT    NOT NULL DEFAULT '',
    lease_length_months  INTEGER,
    source               TEXT    NOT NULL DEFAULT 'manual',
    url                  TEXT    NOT NULL DEFAULT '',
    notes                TEXT    NOT NULL DEFAULT '',
    attributes           TEXT    NOT NULL DEFAULT '{}',   -- JSON: flexible feature flags
    status               TEXT    NOT NULL DEFAULT 'active',
    created_at           TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS preferences (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    key         TEXT    NOT NULL UNIQUE,
    label       TEXT    NOT NULL,
    tier        TEXT    NOT NULL,                         -- must / nice / deal_breaker
    weight      REAL    NOT NULL DEFAULT 1,
    params      TEXT    NOT NULL DEFAULT '{}',            -- JSON: scoring spec
    active      INTEGER NOT NULL DEFAULT 1,
    rationale   TEXT    NOT NULL DEFAULT '',
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS feedback_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id  INTEGER NOT NULL REFERENCES listings(id),
    kind        TEXT    NOT NULL,                         -- like / save / undecided / reject
    reason      TEXT    NOT NULL DEFAULT '',
    created_at  TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS scores (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id      INTEGER NOT NULL REFERENCES listings(id),
    total           REAL    NOT NULL,
    blocked         INTEGER NOT NULL DEFAULT 0,
    breakdown       TEXT    NOT NULL DEFAULT '[]',        -- JSON: per-dimension detail
    flags           TEXT    NOT NULL DEFAULT '[]',        -- JSON: surfaced risks
    metrics         TEXT    NOT NULL DEFAULT '{}',        -- JSON: derived NYC numbers
    engine_version  TEXT    NOT NULL DEFAULT '',
    created_at      TEXT    NOT NULL
);

-- Append-only memory / fossil record. Never updated in place, never trimmed.
CREATE TABLE IF NOT EXISTS decision_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type  TEXT    NOT NULL,
    summary     TEXT    NOT NULL DEFAULT '',
    listing_id  INTEGER,
    payload     TEXT    NOT NULL DEFAULT '{}',            -- JSON
    created_at  TEXT    NOT NULL
);

-- Editable, user-facing settings (budget, income, commute anchor, ...).
CREATE TABLE IF NOT EXISTS settings (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL                                  -- JSON-encoded value
);

CREATE INDEX IF NOT EXISTS idx_scores_listing ON scores(listing_id);
CREATE INDEX IF NOT EXISTS idx_feedback_listing ON feedback_events(listing_id);
CREATE INDEX IF NOT EXISTS idx_listings_status ON listings(status);
"""


def connect() -> sqlite3.Connection:
    """Open a connection to the local database, creating the data dir if needed."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    """Create all tables if they do not already exist."""
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()
