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
    is_no_fee            INTEGER,            -- tri-state: NULL = unknown (unverified)
    tenant_broker_fee    REAL,               -- NULL = unknown
    tenant_hired_broker  INTEGER,            -- tri-state: NULL = unknown
    is_rent_stabilized   INTEGER,            -- tri-state: NULL = unknown
    floor                INTEGER,
    walkup_or_elevator   TEXT    NOT NULL DEFAULT 'unknown',
    laundry              TEXT    NOT NULL DEFAULT 'unknown',
    nearest_subway       TEXT    NOT NULL DEFAULT '',
    subway_lines         TEXT    NOT NULL DEFAULT '',
    security_deposit     REAL,               -- NULL = unknown
    application_fee      REAL,               -- NULL = unknown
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

-- G4 deduplication: display-layer fold groups. A REBUILDABLE materialized view
-- (rescan re-derives it); decision_log (event_type='dedup') is the append-only
-- authority (I6). group_id = 'dg-<canonical/oldest member id>'. Listing rows are
-- NEVER mutated by folding — grouping lives only here.
CREATE TABLE IF NOT EXISTS duplicate_links (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id    TEXT    NOT NULL,
    listing_id  INTEGER NOT NULL REFERENCES listings(id),
    role        TEXT    NOT NULL DEFAULT 'member',        -- primary | member
    confidence  TEXT    NOT NULL DEFAULT 'high',          -- high | medium | low
    status      TEXT    NOT NULL DEFAULT 'suggested',     -- suggested | confirmed
    reasons     TEXT    NOT NULL DEFAULT '[]',            -- JSON: why grouped (I5)
    created_at  TEXT    NOT NULL
);

-- G5 commute cache: keyed (listing_id, anchor_key, mode). anchor_key = a short hash
-- of the rounded anchor coordinates, so a CHANGED anchor mints a new key and stale
-- rows are simply never read (append-only, I6 — nothing is deleted). A latency /
-- freshness nicety, not a cost or privacy mandate (v1.4).
CREATE TABLE IF NOT EXISTS commute_cache (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id  INTEGER NOT NULL REFERENCES listings(id),
    anchor_key  TEXT    NOT NULL,
    mode        TEXT    NOT NULL DEFAULT 'transit',
    minutes     REAL,
    source      TEXT    NOT NULL,                          -- google | subway_graph | rough
    summary     TEXT    NOT NULL DEFAULT '',               -- the I5 derivation / route label
    created_at  TEXT    NOT NULL
);

-- G6 Alyssa->maker feedback channel. A Suggestion is her message ABOUT THE APP to
-- the maker. It is DELIBERATELY SEPARATE from feedback_events (which are her
-- like/reject reactions to LISTINGS, feeding the preference model) and is NEVER an
-- input to scoring. Form-agnostic: kind + payload absorb any future input form with
-- no migration. Append-only (I6): 'archived' is a status, never a delete. reply /
-- replied_at are a reserved one-way -> two-way seam (built, unused).
CREATE TABLE IF NOT EXISTS suggestions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    body        TEXT    NOT NULL,
    kind        TEXT    NOT NULL DEFAULT 'note',            -- note now; later rating / choice / ...
    payload     TEXT    NOT NULL DEFAULT '{}',              -- JSON: future-form bag (no migration)
    context     TEXT    NOT NULL DEFAULT '{}',              -- JSON: route / listing_id / app generation
    status      TEXT    NOT NULL DEFAULT 'new',             -- new | read | archived (never deleted)
    reply       TEXT,                                       -- reserved reply seam (unused — one-way)
    replied_at  TEXT,                                       -- reserved
    created_at  TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_scores_listing ON scores(listing_id);
CREATE INDEX IF NOT EXISTS idx_feedback_listing ON feedback_events(listing_id);
CREATE INDEX IF NOT EXISTS idx_listings_status ON listings(status);
CREATE INDEX IF NOT EXISTS idx_dup_links_group ON duplicate_links(group_id);
CREATE INDEX IF NOT EXISTS idx_dup_links_listing ON duplicate_links(listing_id);
CREATE INDEX IF NOT EXISTS idx_commute_cache ON commute_cache(listing_id, anchor_key, mode);
CREATE INDEX IF NOT EXISTS idx_suggestions_status ON suggestions(status);
"""


def connect() -> sqlite3.Connection:
    """Open a connection to the local database, creating the data dir if needed."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _migrate_fee_columns_nullable(conn) -> None:
    """G2 migration: the fee / deposit / stabilization columns became TRI-STATE
    (NULL = unknown). A database created before G2 has them ``NOT NULL``, which
    would reject an unverified discovery stub. Rebuild ``listings`` nullable,
    preserving every existing row and id. Idempotent — a no-op once nullable."""
    info = {row["name"]: row for row in conn.execute("PRAGMA table_info(listings)")}
    col = info.get("is_no_fee")
    if not col or col["notnull"] == 0:
        return  # fresh DB (new schema) or already migrated — nothing to do
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executescript(
        """
        BEGIN;
        CREATE TABLE listings_g2 (
            id                   INTEGER PRIMARY KEY AUTOINCREMENT,
            title                TEXT    NOT NULL DEFAULT '',
            address              TEXT    NOT NULL DEFAULT '',
            neighborhood         TEXT    NOT NULL DEFAULT '',
            unit_type            TEXT    NOT NULL DEFAULT '',
            bedrooms             REAL    NOT NULL DEFAULT 0,
            sqft                 INTEGER,
            rent                 REAL    NOT NULL DEFAULT 0,
            is_no_fee            INTEGER,
            tenant_broker_fee    REAL,
            tenant_hired_broker  INTEGER,
            is_rent_stabilized   INTEGER,
            floor                INTEGER,
            walkup_or_elevator   TEXT    NOT NULL DEFAULT 'unknown',
            laundry              TEXT    NOT NULL DEFAULT 'unknown',
            nearest_subway       TEXT    NOT NULL DEFAULT '',
            subway_lines         TEXT    NOT NULL DEFAULT '',
            security_deposit     REAL,
            application_fee      REAL,
            utilities_included   TEXT    NOT NULL DEFAULT '',
            lease_length_months  INTEGER,
            source               TEXT    NOT NULL DEFAULT 'manual',
            url                  TEXT    NOT NULL DEFAULT '',
            notes                TEXT    NOT NULL DEFAULT '',
            attributes           TEXT    NOT NULL DEFAULT '{}',
            status               TEXT    NOT NULL DEFAULT 'active',
            created_at           TEXT    NOT NULL
        );
        INSERT INTO listings_g2 SELECT * FROM listings;
        DROP TABLE listings;
        ALTER TABLE listings_g2 RENAME TO listings;
        CREATE INDEX IF NOT EXISTS idx_listings_status ON listings(status);
        COMMIT;
        """
    )
    conn.execute("PRAGMA foreign_keys = ON")


def init_db() -> None:
    """Create all tables if they do not already exist, then run lightweight,
    idempotent migrations (kept here so evolution rarely needs manual DB work)."""
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        _migrate_fee_columns_nullable(conn)
        conn.commit()
    finally:
        conn.close()
