"""Persistence for G10 vision results — the ``media_vision`` table + the listing-level
visual-profile rollup into ``listings.attributes`` (namespaced by engine, so multiple
tournament finalists coexist without clobbering each other).

Cache discipline: a result is keyed by (media_id, engine, model) — the image content_hash is a
preferred but NOT required part of the key, because it is HOST-DEPENDENT (see get_cached).
Each image is analyzed once per engine+model and a re-run reuses it (cost + determinism).
Additive + append-only (I6): a re-analysis mints a new row; nothing is trimmed. One exception, by
design (G20): a ``raw_only`` row is a placeholder for a FAILED read, not a reading, and a successful
retry replaces it in place (the cache key is UNIQUE). The failure is never lost: a
``vision_retry_replaced`` event is appended to ``decision_log`` before the placeholder is replaced. The row
keeps its id, so a reader that takes "the highest id" across several models or hashes of one photo can
see an older reading first; readers that need one model's newest reading filter by model. The listing
profile in attributes is a REBUILDABLE rollup.
"""
from __future__ import annotations

import json

from ..models import utcnow_iso


def readable_gallery(alias=""):
    """THE predicate for "a gallery photo the vision analyzer can actually read".

    A row is readable with EITHER a local file OR a CDN ``source_url`` — ``engines._image_ref``
    accepts both. Every selector / estimator / counter MUST use this one source of truth. Filtering
    on ``local_path`` alone (the old behaviour) made freshly captured CDN-only photos invisible to
    vision, and let the G14 marker's denominator disagree with its numerator ("Read 27 of 0").

    ``alias`` prefixes the columns for a JOINed query: readable_gallery("m") -> "m.variant='gallery' AND ...".
    """
    p = "{}.".format(alias) if alias else ""
    return ("{p}variant='gallery' AND ({p}local_path IS NOT NULL "
            "OR COALESCE({p}source_url,'') <> '')".format(p=p))


def get_cached(conn, media_id, engine, model, content_hash):
    """The stored VisionResult for this image+engine+model, or None (cache miss).

    Two-step lookup. The exact (media_id, engine, model, content_hash) row wins. On a miss we retry
    WITHOUT the content_hash and accept any ``analyzed`` row for this media+engine+model — because
    content_hash is HOST-DEPENDENT: it is the local file's byte-hash where the image archive exists,
    and sha256(source_url) where it does not (e.g. Railway, which holds the DB but no images). Gating
    the cache on it made the hosted mine re-analyze — and re-bill — work already done locally.

    media_id is a safe identity: a StreetEasy/zillowstatic ``source_url`` is content-addressed
    (fp/<hash>-<size>.webp), so a different image is a different url and therefore a different media
    row — the image under a media_id does not change. A forced re-analysis is still available via
    ``use_cache=False``.
    """
    exact = conn.execute(
        "SELECT * FROM media_vision WHERE media_id=? AND engine=? AND model=? AND content_hash=? "
        "ORDER BY id DESC LIMIT 1",
        (media_id, engine, model, content_hash or ""),
    ).fetchone()
    if exact is not None and exact["parse_status"] == "analyzed":
        return row_to_result(exact)
    # host-independent fallback (never re-bill) — an ANALYZED reading under another host's hash wins
    # over a failed placeholder under this host's hash (G20 review: the placeholder used to hide it)
    row = conn.execute(
        "SELECT * FROM media_vision WHERE media_id=? AND engine=? AND model=? "
        "AND parse_status='analyzed' ORDER BY id DESC LIMIT 1",
        (media_id, engine, model),
    ).fetchone()
    if row is not None:
        return row_to_result(row)
    return row_to_result(exact) if exact else None


def row_to_result(row):
    if row is None:
        return None
    try:
        features = json.loads(row["features_json"] or "[]")
    except (TypeError, ValueError):
        features = []
    appeal = None
    if row["appeal"] is not None:
        try:
            cues = json.loads(row["appeal_cues"] or "[]")
        except (TypeError, ValueError):
            cues = []
        appeal = {"score": row["appeal"], "basis": "subjective", "confidence": None, "cues": cues}
    red = [f for f in features if f.get("_red")]
    feats = [f for f in features if not f.get("_red")]
    return {
        "media_id": row["media_id"], "room_type": row["room_type"], "caption": row["caption"],
        "features": feats, "red_flags": red, "appeal": appeal,
        "parse_status": row["parse_status"], "engine": row["engine"], "model": row["model"],
        "engine_version": row["engine_version"], "analyzed_at": row["analyzed_at"],
    }


def write_vision(conn, media_id, listing_id, engine, model, content_hash, result, engine_version=""):
    """Persist one per-image VisionResult (idempotent on the cache key). Returns the
    stored VisionResult (fresh or pre-existing).

    A ``raw_only`` row (a failed read) is a placeholder, not a result: the analyzer treats it as a cache
    miss and retries, so a retry that SUCCEEDS replaces the placeholder in place (the cache key is UNIQUE,
    so a second row cannot be added). Before G20 the stale placeholder was returned instead and the photo
    stayed unreadable forever. Nothing is lost (I6): the failed attempt stays in ``decision_log`` as its
    ``outbound_vision`` event, logged at send time. An analyzed row is never overwritten."""
    existing = get_cached(conn, media_id, engine, model, content_hash)
    if existing is not None and (existing.get("parse_status") == "analyzed"
                                 or result.get("parse_status") != "analyzed"):
        return existing
    now = utcnow_iso()
    # red_flags are stored inside features_json tagged with _red, so one column round-trips both
    merged = [dict(f) for f in (result.get("features") or [])]
    for rf in result.get("red_flags") or []:
        r = dict(rf); r["_red"] = True; merged.append(r)
    appeal = result.get("appeal") or {}
    placeholder = conn.execute(
        "SELECT id FROM media_vision WHERE media_id=? AND engine=? AND model=? AND content_hash=? "
        "AND parse_status='raw_only'", (media_id, engine, model, content_hash or "")).fetchone()
    if placeholder is not None:
        # The failure is recorded for good before its placeholder is replaced (I6): the send-time
        # outbound_vision events look the same for failed and successful calls, so without this event
        # nothing would show that this photo's first read failed.
        conn.execute(
            "INSERT INTO decision_log (event_type, summary, listing_id, payload, created_at) VALUES (?,?,?,?,?)",
            ("vision_retry_replaced",
             "A failed photo read (media %s, %s / %s) was retried successfully; the failure placeholder was "
             "replaced by the reading." % (media_id, engine, model), listing_id,
             json.dumps({"media_id": media_id, "engine": engine, "model": model,
                         "media_vision_id": placeholder["id"], "replaced": "raw_only",
                         "engine_version": engine_version}), now))
        conn.execute(
            "UPDATE media_vision SET listing_id=?, room_type=?, caption=?, features_json=?, appeal=?, "
            "appeal_cues=?, parse_status='analyzed', engine_version=?, analyzed_at=? WHERE id=?",
            (listing_id, result.get("room_type") or "", result.get("caption") or "",
             json.dumps(merged, ensure_ascii=False), appeal.get("score"),
             json.dumps(appeal.get("cues") or [], ensure_ascii=False), engine_version, now, placeholder["id"]))
        conn.commit()
        return get_cached(conn, media_id, engine, model, content_hash)
    conn.execute(
        "INSERT INTO media_vision (media_id, listing_id, engine, model, content_hash, room_type, "
        "caption, features_json, appeal, appeal_cues, parse_status, engine_version, analyzed_at, "
        "created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (media_id, listing_id, engine, model, content_hash or "", result.get("room_type") or "",
         result.get("caption") or "", json.dumps(merged, ensure_ascii=False),
         appeal.get("score"), json.dumps(appeal.get("cues") or [], ensure_ascii=False),
         result.get("parse_status") or "analyzed", engine_version, now, now),
    )
    conn.commit()
    return get_cached(conn, media_id, engine, model, content_hash)


def list_listing_vision(conn, listing_id, engine, model=None):
    """All stored per-image results for a listing under one engine (optionally model)."""
    if model:
        rows = conn.execute(
            "SELECT * FROM media_vision WHERE listing_id=? AND engine=? AND model=? ORDER BY id",
            (listing_id, engine, model)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM media_vision WHERE listing_id=? AND engine=? ORDER BY id",
            (listing_id, engine)).fetchall()
    return [row_to_result(r) for r in rows]


def write_listing_profile(conn, listing_id, engine, profile):
    """Write the aggregated visual profile into listings.attributes under
    ``vision_profile.<engine>`` (a rebuildable rollup; namespaced so finalists coexist).
    Never wired to scoring this gen — it just sits there, inspectable.

    Atomic (G20 review): the read-modify-write of the attributes cell runs inside ``BEGIN
    IMMEDIATE`` (when the connection has no transaction open), so a verdict another connection
    commits meanwhile — a person's approval, set by hand (I7) — is re-read here, never written over
    with a stale copy. A cell that does not parse as a JSON object is SKIPPED, never rewritten (the
    profile is rebuildable; the cell may hold what nothing else can rebuild). Returns True when the
    profile was written."""
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT attributes FROM listings WHERE id=?", (listing_id,)).fetchone()
        try:
            attrs = json.loads(row["attributes"] or "{}") if row is not None else None
        except (TypeError, ValueError):
            attrs = None
        if not isinstance(attrs, dict):             # no listing, or an unreadable cell: leave it alone
            if own:
                conn.rollback()
            return False
        vp = attrs.get("vision_profile")
        if not isinstance(vp, dict):
            vp = {}
        vp[engine] = profile
        attrs["vision_profile"] = vp
        conn.execute("UPDATE listings SET attributes=? WHERE id=?",
                     (json.dumps(attrs, ensure_ascii=False), listing_id))
        conn.commit()
        return True
    except Exception:
        if own:
            conn.rollback()
        raise


def coverage(conn):
    """Honest vision-coverage counts for the Lab report (measured, not claimed)."""
    def c(sql):
        return conn.execute(sql).fetchone()[0]

    return {
        "gallery_photos": c("SELECT COUNT(*) FROM listing_media WHERE " + readable_gallery()),
        "analyzed_images": c("SELECT COUNT(DISTINCT media_id) FROM media_vision"),
        "vision_rows": c("SELECT COUNT(*) FROM media_vision"),
        "listings_with_vision": c("SELECT COUNT(DISTINCT listing_id) FROM media_vision"),
        "by_engine": {r["engine"]: r["n"] for r in conn.execute(
            "SELECT engine, COUNT(*) n FROM media_vision GROUP BY engine")},
    }
