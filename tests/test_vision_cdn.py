"""Regression: vision must work on a host with NO local image archive (the Railway shape).

The ``e11308f`` hotfix fixed only the ANALYZER (``engines._image_ref``: the local file, else the CDN
url). Two layers still assumed a local archive and broke silently:

1. **SELECTOR.** Nine queries filtered ``local_path IS NOT NULL``, so a freshly captured CDN-only photo
   (``source_url`` set, nothing downloaded) was invisible to vision: the mine skipped its listing, the
   Lab picker hid it, and the G14 denominator did not count it — which, once the numerator started
   counting it, would render an impossible "Read 27 of 0 gallery photos" (an I2 over-claim).
2. **CACHE KEY.** ``store.get_cached`` keyed on the HOST-DEPENDENT ``content_hash`` (the local file's
   byte-hash where the archive exists, ``sha256(source_url)`` where it does not), so on a host without
   the archive the cache ALWAYS missed and the mine re-analyzed — and re-billed — work already done.

These tests pin both: every selector goes through the ONE ``store.readable_gallery()`` predicate, and
the cache is host-independent.
"""
from starlette.testclient import TestClient

from nest import db, services
from nest.models import Listing
from nest.vision import engines as vengines, present, store as vstore
from nest.vision.present import ENGINE

MODEL = "gpt-5-mini"


def _listing(repo, addr="1 CDN Way"):
    l = Listing(address=addr, rent=2000)
    l.id = repo.add_listing(l)
    services.score_and_store(repo, l, log=False)
    return l


def _media(conn, listing_id, n, local=True):
    """Insert n gallery rows. ``local=False`` -> the NEW-CAPTURE shape: a real source_url and NO
    local_path (nothing was ever downloaded)."""
    ids = []
    for i in range(n):
        cur = conn.execute(
            "INSERT INTO listing_media (listing_id, source_url, variant, local_path, "
            "download_status, position, created_at) VALUES (?,?,?,?,?,?,?)",
            (listing_id, "https://photos.zillowstatic.com/fp/h%d-%d.webp" % (listing_id, i),
             "gallery", ("/local/%d/%d.webp" % (listing_id, i)) if local else None,
             "done" if local else "pending", i, "2026-07-13T00:00:00"))
        ids.append(cur.lastrowid)
    conn.commit()
    return ids


def _result(mid, status="analyzed"):
    return {"media_id": mid, "room_type": "kitchen", "caption": "c", "features": [],
            "red_flags": [], "appeal": {"score": 50, "confidence": 0.5, "cues": []},
            "parse_status": status}


def _write(conn, mid, lid, chash, status="analyzed"):
    vstore.write_vision(conn, mid, lid, ENGINE, MODEL, chash, _result(mid, status),
                        engine_version="1")
    conn.commit()


# --------------------------------------------------------------------------- #
#  1. SELECTOR — a CDN-only photo is visible to EVERY vision selector
# --------------------------------------------------------------------------- #
def test_gallery_media_selects_cdn_only_photos(repo):
    l = _listing(repo)
    conn = db.connect()
    _media(conn, l.id, 3, local=False)
    rows = vengines._gallery_media(conn, l.id)
    conn.close()
    assert len(rows) == 3, "CDN-only photos must be selectable — they were invisible to vision"
    assert all(r["local_path"] is None and r["source_url"] for r in rows)
    # ...and the analyzer can genuinely read what the selector handed it
    assert all(vengines._image_ref(r).startswith("http") for r in rows)


def test_survivor_estimate_counts_cdn_only_photos(repo):
    """The spend-confirm estimate MUST use the same predicate as the run, or it lies to the Human."""
    l = _listing(repo)
    conn = db.connect()
    _media(conn, l.id, 5, local=False)
    est = vengines.survivor_estimate(conn, k=8)
    conn.close()
    assert est["listings"] == 1 and est["total_photos"] == 5 and est["survivors"] == 5


def test_coverage_stat_counts_cdn_only_photos(repo):
    l = _listing(repo)
    conn = db.connect()
    _media(conn, l.id, 2, local=False)
    cov = vstore.coverage(conn)
    conn.close()
    assert cov["gallery_photos"] == 2


def test_readable_gallery_is_one_predicate_and_supports_an_alias():
    plain, aliased = vstore.readable_gallery(), vstore.readable_gallery("m")
    assert plain.startswith("variant='gallery'") and "source_url" in plain
    assert "m.variant='gallery'" in aliased and "m.local_path" in aliased and "m.source_url" in aliased


def test_vision_lab_picker_lists_a_cdn_only_listing(repo):
    """A freshly captured listing must be SELECTABLE in the Lab, or it can never be analyzed at all."""
    from nest.web.app import app
    l = _listing(repo, "9 Capture Street")
    conn = db.connect()
    _media(conn, l.id, 4, local=False)
    conn.close()
    r = TestClient(app).get("/develop/vision")
    assert r.status_code == 200
    assert "9 Capture Street" in r.text


# --------------------------------------------------------------------------- #
#  2. CACHE — host-independent, so a hosted re-run never re-analyzes (never re-bills)
# --------------------------------------------------------------------------- #
def test_cache_hits_when_the_content_hash_is_host_dependent(repo):
    """Analyzed locally under the FILE byte-hash; looked up on a host with no archive under the URL
    hash. This exact mismatch re-analyzed 82 photos and burned $0.82 on Railway."""
    l = _listing(repo)
    conn = db.connect()
    mid = _media(conn, l.id, 1)[0]
    _write(conn, mid, l.id, "local-file-byte-hash")                 # what the local mine stored
    hit = vstore.get_cached(conn, mid, ENGINE, MODEL, "sha256-of-source-url")   # what Railway asks
    conn.close()
    assert hit is not None, "a host-dependent content_hash must NOT force a re-analysis"
    assert hit["room_type"] == "kitchen"


def test_cache_fallback_ignores_non_analyzed_rows(repo):
    """A degraded / raw_only row is NOT a hit — a transient failure must be retried, not frozen in."""
    l = _listing(repo)
    conn = db.connect()
    mid = _media(conn, l.id, 1)[0]
    _write(conn, mid, l.id, "h1", status="raw_only")
    miss = vstore.get_cached(conn, mid, ENGINE, MODEL, "a-different-hash")
    conn.close()
    assert miss is None


def test_cache_still_separates_engine_and_model(repo):
    """The fallback drops ONLY the content_hash — engine+model remain part of the identity."""
    l = _listing(repo)
    conn = db.connect()
    mid = _media(conn, l.id, 1)[0]
    _write(conn, mid, l.id, "h1")
    assert vstore.get_cached(conn, mid, "vision_atlas_v1", MODEL, "h1") is None
    assert vstore.get_cached(conn, mid, ENGINE, "gpt-5", "h1") is None
    assert vstore.get_cached(conn, mid, ENGINE, MODEL, "h1") is not None
    conn.close()


# --------------------------------------------------------------------------- #
#  3. HONESTY (I2) — the denominator must count what the analyzer reads
# --------------------------------------------------------------------------- #
def test_g14_provenance_never_claims_more_than_available_on_a_cdn_only_listing(repo):
    """Fixing the selector WITHOUT the denominator would render "Read 3 of 0" — a fabricated number."""
    l = _listing(repo, "3 Honest Avenue")
    conn = db.connect()
    ids = _media(conn, l.id, 3, local=False)
    per = []
    for mid in ids:
        _write(conn, mid, l.id, "u%d" % mid)
        per.append(_result(mid))
    vstore.write_listing_profile(conn, l.id, ENGINE, vengines.aggregate(per))
    conn.commit()
    view = present.listing_view(conn, repo.get_listing(l.id))
    conn.close()
    assert view is not None
    assert view["available"] == 3, "the denominator must count the CDN-only photos the analyzer reads"
    assert view["analyzed"] == 3
    assert view["dropped"] == 0
    assert "Read 3 of 3 gallery photos" in view["provenance"]
    assert "of 0" not in view["provenance"]
