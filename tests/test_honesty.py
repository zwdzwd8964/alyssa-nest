"""Honesty guards (G2) — the I2 hard limit made concrete.

Unverified data (a discovery stub, or a manual entry left blank) must NEVER be
fabricated into a definite "no fee" or an understated move-in cost. These tests
pin the exact fabrications the G2 tournament's adversarial refuters flagged, so a
future change can't silently reintroduce them.
"""
import sqlite3

from nest import config, db
from nest.domain import nyc_rules
from nest.models import Listing, Preference
from nest.scoring import get_engine

CONFIG = {"budget_max": 3800, "income_annual": 120000, "has_guarantor": False, "walkup_floor_limit": 5}


def _no_broker_fee_pref():
    return Preference(
        key="no_broker_fee", label="No tenant-paid broker fee", tier="must", weight=5.0,
        params={"mode": "condition", "cond": {"kind": "num_lte", "field": "tenant_broker_fee", "value": 0}},
    )


def _codes(assessment):
    return {f["code"] for f in assessment["flags"]}


# ---------------------------------------------------------------------------
# Unverified stubs stay honest
# ---------------------------------------------------------------------------
def test_unverified_stub_upfront_cost_is_partial_not_fabricated():
    stub = Listing(rent=3000)  # fee/deposit fields default None = unknown
    up = nyc_rules.upfront_cost(stub)
    assert up["total"] == 3000                     # only the KNOWN first month
    assert up["complete"] is False
    assert "security_deposit" in up["unknown_components"]
    assert up["security_deposit"] is None          # never fabricated as $0


def test_unverified_stub_gets_fees_unverified_flag():
    stub = Listing(rent=3000)
    assert "fees_unverified" in _codes(nyc_rules.assess_listing(stub, CONFIG))


def test_unknown_broker_fee_scores_unknown_not_a_free_five():
    # The refuters' headline bug: a stub's default fee made no_broker_fee earn 5/5.
    stub = Listing(rent=3000)  # tenant_broker_fee is None (unknown)
    result = get_engine("weighted_rule_v0").score(stub, [_no_broker_fee_pref()], CONFIG)
    dim = next(d for d in result.breakdown if d.key == "no_broker_fee")
    assert dim.state == "unknown"
    assert dim.earned == 0.0                       # NOT a fabricated 5.0


def test_unknown_deposit_never_flagged_and_never_crashes():
    # None must not be compared with > (would TypeError) nor treated as $0.
    stub = Listing(rent=3000)  # security_deposit / application_fee None
    codes = _codes(nyc_rules.assess_listing(stub, CONFIG))
    assert "deposit_over_cap" not in codes
    assert "application_fee_high" not in codes


# ---------------------------------------------------------------------------
# Verified listings are unaffected — confirmed data still earns credit
# ---------------------------------------------------------------------------
def test_confirmed_no_fee_still_earns_full_credit_and_is_complete():
    verified = Listing(rent=3000, is_no_fee=True, tenant_broker_fee=0.0,
                       security_deposit=3000, application_fee=20)
    result = get_engine("weighted_rule_v0").score(verified, [_no_broker_fee_pref()], CONFIG)
    dim = next(d for d in result.breakdown if d.key == "no_broker_fee")
    assert dim.earned == 5.0                        # confirmed no fee = full credit
    assert "fees_unverified" not in {f["code"] for f in result.flags}
    assert result.metrics["upfront_complete"] is True
    assert result.metrics["upfront_cost"] == 3000 + 3000 + 20


# ---------------------------------------------------------------------------
# The G2 schema migration (pre-G2 NOT NULL -> nullable tri-state)
# ---------------------------------------------------------------------------
_PRE_G2_LISTINGS = """
CREATE TABLE listings (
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
    attributes           TEXT    NOT NULL DEFAULT '{}',
    status               TEXT    NOT NULL DEFAULT 'active',
    created_at           TEXT    NOT NULL
);
"""


def test_g2_migration_makes_fee_columns_nullable_and_preserves_rows(tmp_path, monkeypatch):
    db_file = tmp_path / "pre_g2.db"
    conn = sqlite3.connect(db_file)
    conn.executescript(_PRE_G2_LISTINGS)
    conn.execute(
        "INSERT INTO listings (title, rent, is_no_fee, tenant_broker_fee, "
        "tenant_hired_broker, is_rent_stabilized, security_deposit, application_fee, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        ("Old verified place", 3000, 0, 3600, 0, 1, 3000, 20, "2026-01-01T00:00:00+00:00"),
    )
    conn.commit()
    conn.close()

    # Point db at this pre-G2 file and run the schema init + migration.
    monkeypatch.setattr(db, "DB_PATH", db_file)
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    db.init_db()

    conn = sqlite3.connect(db_file)
    conn.row_factory = sqlite3.Row
    info = {r["name"]: r for r in conn.execute("PRAGMA table_info(listings)")}
    # Columns are now nullable...
    assert info["is_no_fee"]["notnull"] == 0
    assert info["security_deposit"]["notnull"] == 0
    # ...the existing row survived unchanged...
    row = conn.execute("SELECT title, rent, tenant_broker_fee FROM listings").fetchone()
    assert row["title"] == "Old verified place" and row["rent"] == 3000 and row["tenant_broker_fee"] == 3600
    # ...and an unverified stub (NULL fees) can now be stored.
    conn.execute(
        "INSERT INTO listings (title, rent, is_no_fee, security_deposit, created_at) "
        "VALUES ('stub', 2800, NULL, NULL, '2026-01-02T00:00:00+00:00')",
    )
    conn.commit()
    stub = conn.execute("SELECT is_no_fee, security_deposit FROM listings WHERE title='stub'").fetchone()
    assert stub["is_no_fee"] is None and stub["security_deposit"] is None
    conn.close()
