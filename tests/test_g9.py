"""G9 — data foundation: unit-centric schema + 482-row migration + the is_no_fee
honesty fix + the RSC/ld+json grounded detail parser (tournament winner) + raw
snapshot persistence + the archive backfill.

Load-bearing honesty: the migration preserves every row/id and links units without
inventing them (I6); the is_no_fee=False-from-tag-absence crack is reset to NULL and
logged (I2/I3); the parser emits only values grounded in the payload (unknown -> NULL,
malformed -> no crash) and recovers property-history / transit / media blocks;
snapshots dedup by a volatile-stripped content_hash (versioning changes for free);
backfill fills only NULLs and never clobbers a known value.
"""
import glob
import json
import re

import pytest

from nest import data_foundation as df
from nest import db, normalize, services
from nest.models import Listing
from nest.repository import Repository
from nest.sources import se_detail

DETAIL_RE = re.compile(r"/building/[^/?#]+/[^/?#]+|/rental/\d+")


def _detail_captures(limit=None):
    out = []
    for path in sorted(glob.glob("data_test/captures/raw-*.json")):
        try:
            cap = json.load(open(path, encoding="utf-8"))
        except Exception:
            continue
        if DETAIL_RE.search((cap.get("url") or "").split("?")[0]):
            out.append(cap)
            if limit and len(out) >= limit:
                break
    return out


def _add(repo, **kw):
    l = Listing(**kw)
    l.id = repo.add_listing(l)
    return l.id


# --- normalize: identity + hash (the two named failure points) ---------------
def test_canonical_address_collapses_abbreviation_collision():
    a = normalize.canonical_address("1277 E 14th St")
    b = normalize.canonical_address("1277 East 14th Street #708A")
    assert a == b == "1277 east 14th street"


def test_building_slug_url_first_then_address():
    assert normalize.building_slug("https://streeteasy.com/building/180-riverside-blvd/15e") == "180-riverside-blvd"
    assert normalize.building_slug("https://streeteasy.com/rental/5084524") == "rental-5084524"
    assert normalize.unit_number("https://streeteasy.com/building/x-st/4d") == "4d"


def test_content_hash_ignores_volatile_noise():
    a = {"price": 2500, "capturedAt": "2026-07-05T10:00", "viewCount": 12}
    b = {"price": 2500, "capturedAt": "2026-07-05T11:59", "viewCount": 99}
    c = {"price": 2600, "capturedAt": "2026-07-05T10:00", "viewCount": 12}
    assert normalize.content_hash(a) == normalize.content_hash(b)   # only volatile differs
    assert normalize.content_hash(a) != normalize.content_hash(c)   # real change -> new hash


# --- migration: entity linking + preservation + idempotency ------------------
def test_migration_links_units_preserves_rows_and_is_idempotent(repo):
    ids = [
        _add(repo, address="1011 Ocean Avenue #4D", url="https://streeteasy.com/building/1011-ocean-avenue-brooklyn/4d", source="streeteasy"),
        _add(repo, address="1011 Ocean Avenue #5D", url="https://streeteasy.com/building/1011-ocean-avenue-brooklyn/5d", source="streeteasy"),
        _add(repo, address="", url="", source="manual"),   # no slug derivable -> honest unlinked gap
    ]
    conn = db.connect()
    rep = df.run_migration(conn)
    # two units in ONE shared building; the URL-less manual row is an honest unlinked gap
    assert rep["buildings"] == 1 and rep["units"] == 2 and rep["linked"] == 2
    # every row + id preserved (I6)
    kept = {r["id"] for r in conn.execute("SELECT id FROM listings")}
    assert kept == set(ids)
    # first/last seen seeded
    assert all(r["first_seen_at"] and r["last_seen_at"]
               for r in conn.execute("SELECT first_seen_at, last_seen_at FROM listings"))
    # idempotent: re-run links nothing new
    rep2 = df.run_migration(conn)
    assert rep2["linked"] == 0 and rep2["buildings"] == 1 and rep2["units"] == 2
    conn.close()


def test_is_no_fee_honesty_fix_resets_only_the_crack(repo):
    stub = _add(repo, address="A", url="https://streeteasy.com/building/a/1", source="streeteasy", is_no_fee=False)
    badge = _add(repo, address="B", url="https://streeteasy.com/building/b/2", source="streeteasy", is_no_fee=True)
    verified = _add(repo, address="C", url="https://streeteasy.com/building/c/3", source="streeteasy", is_no_fee=False, tenant_broker_fee=3000)
    manual = _add(repo, address="D", source="manual", is_no_fee=False)
    conn = db.connect()
    rep = df.run_migration(conn)
    assert rep["no_fee_reset"] == 1                                   # only the bare search stub
    got = {r["id"]: r["is_no_fee"] for r in conn.execute("SELECT id, is_no_fee FROM listings")}
    assert got[stub] is None                                          # crack -> NULL (honest)
    assert got[badge] == 1                                            # a real 'no fee' badge stays
    assert got[verified] == 0                                         # detail-verified False untouched
    assert got[manual] == 0                                           # manual value untouched
    assert any(d.event_type == "migration" and "is_no_fee" in d.summary for d in repo.list_decisions())
    # idempotent: the destructive reset is gated, never runs twice
    assert df.run_migration(conn)["no_fee_reset"] == 0
    conn.close()


# --- the parser (tournament winner): grounded, block-recovering, never crashes -
def test_parser_is_grounded_and_recovers_blocks_over_archive():
    caps = _detail_captures(limit=12)
    if not caps:
        pytest.skip("no detail-page captures on disk")
    total_hist = total_transit = total_media = 0
    for cap in caps:
        r = se_detail.parse_detail(cap["html"], cap["url"])
        html = cap["html"]
        # grounding (I2): a promoted description / deposit MUST appear in the payload
        if r.get("description"):
            import html as H
            assert (r["description"][:40] in html) or (H.unescape(r["description"][:40]) in html)
        if r.get("security_deposit"):
            assert str(int(r["security_deposit"])) in html
        # is_no_fee is honest: never True by default (absence is not proof)
        assert r.get("is_no_fee") in (None, False)
        b = r["_blocks"]
        total_hist += len(b["property_history"])
        total_transit += len(b["transit"])
        total_media += len(b["media"])
    assert total_hist and total_transit and total_media           # blocks the old parser dropped


def test_parser_malformed_input_never_crashes():
    r = se_detail.parse_detail("<html>not streeteasy</html>", "https://streeteasy.com/building/x/1")
    assert r["_parse_status"] == "raw_only" and r["_blocks"]["property_history"] == []
    assert se_detail.parse_detail("", "")["_parse_status"] == "raw_only"


def test_parser_conflict_flagged_not_silently_resolved():
    caps = _detail_captures(limit=30)
    if not caps:
        pytest.skip("no detail-page captures on disk")
    # every parsed page exposes a conflicts list (empty when RSC and ld+json agree)
    for cap in caps:
        assert isinstance(se_detail.parse_detail(cap["html"], cap["url"])["_blocks"]["conflicts"], list)


# --- snapshot persistence: dedup + versioning + fail-soft --------------------
def test_snapshot_dedup_versioning_and_last_seen(repo):
    lid = _add(repo, address="A", url="https://streeteasy.com/building/a/1", source="streeteasy")
    conn = db.connect()
    p1 = {"rent": 2500, "capturedAt": "t1"}
    a = df.write_snapshot(conn, lid, "u", p1)
    b = df.write_snapshot(conn, lid, "u", {"rent": 2500, "capturedAt": "t2"})   # volatile-only change
    assert a["action"] == "inserted" and b["action"] == "duplicate"            # same hash -> no dup
    c = df.write_snapshot(conn, lid, "u", {"rent": 2600})                       # real change
    assert c["action"] == "inserted"
    n = conn.execute("SELECT COUNT(*) FROM listing_snapshots WHERE listing_id=?", (lid,)).fetchone()[0]
    assert n == 2                                                               # versioned, not duplicated
    conn.close()


def test_ingest_detail_fills_nulls_seeds_blocks_and_snapshots(repo):
    caps = _detail_captures(limit=1)
    if not caps:
        pytest.skip("no detail-page captures on disk")
    cap = caps[0]
    conn = db.connect()
    res = df.ingest_detail(conn, cap["url"], cap["html"])
    conn.commit()
    lid = res["listing_id"]
    row = conn.execute("SELECT notes, unit_id FROM listings WHERE id=?", (lid,)).fetchone()
    assert (row["notes"] or "").strip()                    # description folded into notes (brain fuel)
    assert row["unit_id"] is not None                      # linked to a unit
    assert conn.execute("SELECT COUNT(*) FROM listing_snapshots WHERE listing_id=?", (lid,)).fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM property_history").fetchone()[0] > 0
    # never clobbers: a second ingest of the same page fills nothing and adds no dup snapshot
    res2 = df.ingest_detail(conn, cap["url"], cap["html"])
    assert res2["changed"] == [] and res2["snapshot"] == "duplicate"
    conn.close()


def test_backfill_never_clobbers_existing_notes(repo):
    caps = _detail_captures(limit=1)
    if not caps:
        pytest.skip("no detail-page captures on disk")
    cap = caps[0]
    lid = _add(repo, address="held", url=cap["url"].split("?")[0], source="streeteasy",
               notes="a human note I already wrote")
    conn = db.connect()
    df.ingest_detail(conn, cap["url"], cap["html"], listing_id=lid)
    conn.commit()
    assert repo.get_listing(lid).notes == "a human note I already wrote"   # preserved
    conn.close()


# --- the live capture path (§3): the URL gate wins over an unreliable kind ----
def test_detail_capture_url_gate_overrides_kind():
    # a true detail page can arrive tagged kind='search' (verified by the tournament)
    assert services._is_detail_capture("search", "https://streeteasy.com/building/x/4d", "<html></html>") is True
    assert services._is_detail_capture("auto", "https://streeteasy.com/for-rent/nyc", "<html></html>") is False
