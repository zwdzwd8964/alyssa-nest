"""SQLite storage: connection handling and schema.

The schema is created with ``CREATE TABLE IF NOT EXISTS`` and carries headroom
(flexible JSON columns, an append-only decision log) so later evolution rarely
needs a destructive migration. This module knows nothing about scoring or the web.
"""
from __future__ import annotations

import contextlib
import contextvars
import sqlite3
from pathlib import Path

from .config import DATA_DIR, DB_PATH  # noqa: F401  (DATA_DIR/DB_PATH stay importable)

# G17: the database a request (or a background job) works on is PINNED for its whole
# duration, so a switch of the active database never splits one capture across two files.
_PINNED: contextvars.ContextVar = contextvars.ContextVar("nest_db_path", default=None)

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

-- G9 hybrid, unit-centric model (data sub-charter §4). The flat `listings` table
-- above is KEPT and evolved (unit_id / first_seen_at / last_seen_at added by the
-- idempotent migration below); these entity + versioning tables are added AROUND
-- it. A physical unit is the entity; a listing is an event in a unit's timeline.
CREATE TABLE IF NOT EXISTS buildings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    slug          TEXT,                                   -- URL building slug = the stable dedup key
    name          TEXT    NOT NULL DEFAULT '',
    address       TEXT    NOT NULL DEFAULT '',            -- canonical (for keying), not display
    neighborhood  TEXT    NOT NULL DEFAULT '',
    borough       TEXT    NOT NULL DEFAULT '',
    lat           REAL,
    lng           REAL,
    unit_count    INTEGER,
    stories       INTEGER,
    year_built    INTEGER,
    building_type TEXT    NOT NULL DEFAULT '',
    amenities_json TEXT   NOT NULL DEFAULT '{}',          -- JSON: building amenities
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS units (                        -- first-class entity
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    building_id  INTEGER NOT NULL REFERENCES buildings(id),
    unit_number  TEXT    NOT NULL DEFAULT '',             -- '' = a whole-building / bare listing
    created_at   TEXT    NOT NULL,
    UNIQUE(building_id, unit_number)
);

-- Immutable capture log. raw_json = the extracted RSC + ld+json payload (compact,
-- LLM-consumable, re-parseable for shape drift) — the director's G9 choice. A
-- changed price/description mints a new content_hash -> a new row (versioned for
-- free); an unknown structure stores parse_status='raw_only' (fail-soft, data kept).
CREATE TABLE IF NOT EXISTS listing_snapshots (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id    INTEGER NOT NULL REFERENCES listings(id),
    captured_at   TEXT    NOT NULL,
    content_hash  TEXT    NOT NULL,
    raw_json      TEXT    NOT NULL DEFAULT '{}',          -- JSON: extracted payload
    parse_status  TEXT    NOT NULL DEFAULT 'parsed',      -- parsed | raw_only
    created_at    TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS listing_media (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id     INTEGER NOT NULL REFERENCES listings(id),
    source_url     TEXT    NOT NULL,
    variant        TEXT    NOT NULL DEFAULT '',            -- gallery | past | floor_plan | screenshot
    position       INTEGER,
    local_path     TEXT,                                   -- NULL until the (deferred) download leaf runs
    downloaded_at  TEXT,
    download_status TEXT   NOT NULL DEFAULT 'pending',     -- pending | done | failed
    created_at     TEXT    NOT NULL,
    UNIQUE(listing_id, source_url)
);

CREATE TABLE IF NOT EXISTS property_history (             -- unit price/event timeline
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    unit_id            INTEGER NOT NULL REFERENCES units(id),
    event_date         TEXT,
    event_type         TEXT    NOT NULL DEFAULT '',        -- listed | rented | price_change | delisted
    price              REAL,
    source_listing_ref TEXT    NOT NULL DEFAULT '',        -- the past StreetEasy listing id
    created_at         TEXT    NOT NULL,
    UNIQUE(unit_id, event_date, event_type, price, source_listing_ref)
);

CREATE TABLE IF NOT EXISTS transit_proximity (            -- precomputed subway proximity
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    building_id   INTEGER NOT NULL REFERENCES buildings(id),
    lines         TEXT    NOT NULL DEFAULT '',             -- "B, Q"
    station       TEXT    NOT NULL DEFAULT '',
    distance_text TEXT    NOT NULL DEFAULT '',             -- "0.2916 miles"
    distance_feet INTEGER,
    created_at    TEXT    NOT NULL,
    UNIQUE(building_id, station, lines)
);

-- G10 vision engine: grounded per-image analysis of the local photo archive. One
-- row per (listing_media, engine, model) — cached by the image content_hash so each
-- image is analyzed once per engine (re-runs reuse it). caption + features_json
-- (each feature carries basis observed|inferred + confidence + cue + source photo,
-- I2) + a labelled subjective appeal estimate (I5, NOT wired to ranking this gen).
-- parse_status='raw_only' records an image we could not analyze (fail-soft).
CREATE TABLE IF NOT EXISTS media_vision (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    media_id       INTEGER NOT NULL REFERENCES listing_media(id),
    listing_id     INTEGER NOT NULL REFERENCES listings(id),
    engine         TEXT    NOT NULL,                    -- vision engine name (tournament finalist)
    model          TEXT    NOT NULL DEFAULT '',         -- gpt-5 | gpt-5-mini | ...
    content_hash   TEXT    NOT NULL DEFAULT '',         -- image bytes hash (the cache key)
    room_type      TEXT    NOT NULL DEFAULT '',
    caption        TEXT    NOT NULL DEFAULT '',
    features_json  TEXT    NOT NULL DEFAULT '[]',        -- JSON: [{name,value,basis,confidence,cue}]
    appeal         REAL,                                 -- subjective 0-100 estimate (labelled)
    appeal_cues    TEXT    NOT NULL DEFAULT '[]',        -- JSON: the cues the estimate rests on
    parse_status   TEXT    NOT NULL DEFAULT 'analyzed',  -- analyzed | raw_only
    engine_version TEXT    NOT NULL DEFAULT '',
    analyzed_at    TEXT    NOT NULL,
    created_at     TEXT    NOT NULL,
    UNIQUE(media_id, engine, model, content_hash)
);

-- G12 API usage & spend ledger (Track B). Append-only (I6): one row per outbound paid
-- call at every choke-point (llm / vision / google), written at response time with the
-- real token/call usage. estimated_cost = usage x a published-price table (an ESTIMATE,
-- labelled — never the provider's actual bill, I2). A billed-but-failed call is still
-- recorded (status='error'). pricing_version lets the dashboard RE-PRICE from raw tokens
-- without rewriting history. decision_log_id back-links to the send-time audit row.
CREATE TABLE IF NOT EXISTS api_usage (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    provider        TEXT    NOT NULL DEFAULT '',          -- openai | google
    step            TEXT    NOT NULL DEFAULT '',          -- llm-enrich | vision-analyze | vision-caption | geocode | matrix | directions
    model           TEXT    NOT NULL DEFAULT '',
    tokens_in       INTEGER NOT NULL DEFAULT 0,
    tokens_out      INTEGER NOT NULL DEFAULT 0,
    images          INTEGER NOT NULL DEFAULT 0,
    google_calls    INTEGER NOT NULL DEFAULT 0,
    estimated_cost  REAL    NOT NULL DEFAULT 0,           -- USD, ESTIMATE (usage x pricing table)
    pricing_version TEXT    NOT NULL DEFAULT '',
    status          TEXT    NOT NULL DEFAULT 'ok',         -- ok | error
    purpose         TEXT    NOT NULL DEFAULT '',
    listing_id      INTEGER,
    decision_log_id INTEGER,                               -- back-link to the send-time outbound_* row
    created_at      TEXT    NOT NULL
);

-- G12 persisted perceptual hash (Track A pre-filter). Keyed by the image content-hash so
-- a webp is decoded ONCE ever; the hash + cheap signals travel with the DB (so a CDN-only
-- host reuses locally-computed values). Rebuildable cache, not authority.
CREATE TABLE IF NOT EXISTS media_phash (
    content_hash  TEXT    PRIMARY KEY,
    dhash         TEXT,                                    -- 64-bit dHash as a string (NULL if undecodable -> never dropped)
    gray_std      REAL,
    min_dim       INTEGER,
    white_frac    REAL,
    created_at    TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_scores_listing ON scores(listing_id);
CREATE INDEX IF NOT EXISTS idx_feedback_listing ON feedback_events(listing_id);
CREATE INDEX IF NOT EXISTS idx_listings_status ON listings(status);
CREATE INDEX IF NOT EXISTS idx_dup_links_group ON duplicate_links(group_id);
CREATE INDEX IF NOT EXISTS idx_dup_links_listing ON duplicate_links(listing_id);
CREATE INDEX IF NOT EXISTS idx_commute_cache ON commute_cache(listing_id, anchor_key, mode);
CREATE INDEX IF NOT EXISTS idx_suggestions_status ON suggestions(status);
CREATE INDEX IF NOT EXISTS idx_buildings_slug ON buildings(slug);
CREATE INDEX IF NOT EXISTS idx_units_building ON units(building_id);
CREATE INDEX IF NOT EXISTS idx_snapshots_listing ON listing_snapshots(listing_id);
CREATE INDEX IF NOT EXISTS idx_snapshots_hash ON listing_snapshots(content_hash);
CREATE INDEX IF NOT EXISTS idx_media_listing ON listing_media(listing_id);
CREATE INDEX IF NOT EXISTS idx_prophist_unit ON property_history(unit_id);
CREATE INDEX IF NOT EXISTS idx_transit_building ON transit_proximity(building_id);
CREATE INDEX IF NOT EXISTS idx_media_vision_media ON media_vision(media_id);
CREATE INDEX IF NOT EXISTS idx_media_vision_listing ON media_vision(listing_id);
CREATE INDEX IF NOT EXISTS idx_media_vision_engine ON media_vision(engine);
"""


def active_path() -> Path:
    """The database file a connection opens now: the one pinned for this request or job,
    else the registry's active database (``databases.active_path``), else ``DB_PATH``."""
    pinned_path = _PINNED.get()
    if pinned_path is not None:
        return pinned_path
    from . import databases
    return databases.active_path()


@contextlib.contextmanager
def pinned(path):
    """Within this block every ``connect()`` opens ``path`` (contextvars: per request /
    thread, copied into a request's worker thread)."""
    token = _PINNED.set(Path(path))
    try:
        yield Path(path)
    finally:
        _PINNED.reset(token)


def connect(path=None) -> sqlite3.Connection:
    """Open a connection to ``path`` (default: ``active_path()``), creating its folder."""
    target = Path(path) if path is not None else active_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # A background vision job (G10) writes from its own thread while web requests read;
    # wait (don't instantly error) for a brief lock instead of raising "database is locked".
    conn.execute("PRAGMA busy_timeout = 8000")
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


def _migrate_g9_columns(conn) -> None:
    """G9 migration (cheap half): evolve the flat ``listings`` table into the
    unit-centric model ADDITIVELY — add ``unit_id`` (FK -> units, NULLABLE until
    backfilled) + ``first_seen_at`` / ``last_seen_at``. Column-adds only, guarded
    by a PRAGMA check, so this is idempotent and safe to run on every init. The
    EXPENSIVE half (entity backfill + the is_no_fee honesty fix) is a one-time
    offline pass in ``data_foundation.run_migration`` — kept out of init so a
    per-request open never loops over every row."""
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(listings)")}
    if "unit_id" not in cols:
        conn.execute("ALTER TABLE listings ADD COLUMN unit_id INTEGER REFERENCES units(id)")
    if "first_seen_at" not in cols:
        conn.execute("ALTER TABLE listings ADD COLUMN first_seen_at TEXT")
    if "last_seen_at" not in cols:
        conn.execute("ALTER TABLE listings ADD COLUMN last_seen_at TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_listings_unit ON listings(unit_id)")


def _migrate_g16_columns(conn) -> None:
    """G16 (unit identity): additive only, guarded, idempotent — cheap enough for every
    init. The row backfill is the one-time, marker-gated
    ``data_foundation.run_g16_migration``.

    * ``buildings.locality`` / ``address_key`` — the natural key '<identity address>|<locality>';
      ``merged_into`` marks a building folded into another (the row is kept, I6).
    * ``units.provisional`` — a listing with no unit number gets its own unit until a person
      links it to a real one; ``merged_into`` as for buildings.
    * ``listings.se_listing_id`` — the StreetEasy listing ID: two rows with one ID are one ad.
    * ``building_aliases`` — every URL slug a building was seen under.
    * ``listing_observations`` — one append-only row per capture of a listing (the time series
      behind newest-wins and the relist check)."""
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(buildings)")}
    if "locality" not in cols:
        conn.execute("ALTER TABLE buildings ADD COLUMN locality TEXT NOT NULL DEFAULT ''")
    if "address_key" not in cols:
        conn.execute("ALTER TABLE buildings ADD COLUMN address_key TEXT NOT NULL DEFAULT ''")
    if "merged_into" not in cols:
        conn.execute("ALTER TABLE buildings ADD COLUMN merged_into INTEGER REFERENCES buildings(id)")
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(units)")}
    if "provisional" not in cols:
        conn.execute("ALTER TABLE units ADD COLUMN provisional INTEGER NOT NULL DEFAULT 0")
    if "merged_into" not in cols:
        conn.execute("ALTER TABLE units ADD COLUMN merged_into INTEGER REFERENCES units(id)")
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(listings)")}
    if "se_listing_id" not in cols:
        conn.execute("ALTER TABLE listings ADD COLUMN se_listing_id TEXT")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS building_aliases (
            slug        TEXT    PRIMARY KEY,
            building_id INTEGER NOT NULL REFERENCES buildings(id),
            created_at  TEXT    NOT NULL
        );
        CREATE TABLE IF NOT EXISTS listing_observations (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            listing_id  INTEGER NOT NULL REFERENCES listings(id),
            captured_at TEXT    NOT NULL,
            page_kind   TEXT    NOT NULL DEFAULT '',          -- search | detail | backfill
            rent        REAL,
            fields_json TEXT    NOT NULL DEFAULT '{}',        -- JSON: market values seen + changes
            created_at  TEXT    NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_observations_listing ON listing_observations(listing_id);
        CREATE INDEX IF NOT EXISTS idx_listings_se_id ON listings(se_listing_id);
        CREATE INDEX IF NOT EXISTS idx_buildings_address ON buildings(address);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_buildings_address_key
            ON buildings(address_key) WHERE address_key <> '' AND merged_into IS NULL;
        """
    )


def init_db(path=None) -> None:
    """Create all tables if they do not already exist, then run lightweight,
    idempotent migrations (kept here so evolution rarely needs manual DB work).
    ``path`` defaults to the active database (G17)."""
    conn = connect(path)
    try:
        conn.executescript(SCHEMA)
        _migrate_fee_columns_nullable(conn)
        _migrate_g9_columns(conn)
        _migrate_g16_columns(conn)
        conn.commit()
    finally:
        conn.close()
