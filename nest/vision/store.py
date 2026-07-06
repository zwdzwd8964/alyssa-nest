"""Persistence for G10 vision results — the ``media_vision`` table + the listing-level
visual-profile rollup into ``listings.attributes`` (namespaced by engine, so multiple
tournament finalists coexist without clobbering each other).

Cache discipline: a result is keyed by (media_id, engine, model, image content_hash),
so each image is analyzed once per engine+model and a re-run reuses it (cost +
determinism). Additive + append-only (I6): a re-analysis with a changed image mints a
new row; nothing is trimmed. The listing profile in attributes is a REBUILDABLE rollup.
"""
from __future__ import annotations

import json

from ..models import utcnow_iso


def get_cached(conn, media_id, engine, model, content_hash):
    """The stored VisionResult for this image+engine+model, or None (cache miss)."""
    row = conn.execute(
        "SELECT * FROM media_vision WHERE media_id=? AND engine=? AND model=? AND content_hash=? "
        "ORDER BY id DESC LIMIT 1",
        (media_id, engine, model, content_hash or ""),
    ).fetchone()
    return row_to_result(row) if row else None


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
    stored VisionResult (fresh or pre-existing)."""
    existing = get_cached(conn, media_id, engine, model, content_hash)
    if existing is not None:
        return existing
    now = utcnow_iso()
    # red_flags are stored inside features_json tagged with _red, so one column round-trips both
    merged = [dict(f) for f in (result.get("features") or [])]
    for rf in result.get("red_flags") or []:
        r = dict(rf); r["_red"] = True; merged.append(r)
    appeal = result.get("appeal") or {}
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
    Never wired to scoring this gen — it just sits there, inspectable."""
    row = conn.execute("SELECT attributes FROM listings WHERE id=?", (listing_id,)).fetchone()
    if row is None:
        return
    try:
        attrs = json.loads(row["attributes"] or "{}")
    except (TypeError, ValueError):
        attrs = {}
    vp = attrs.get("vision_profile")
    if not isinstance(vp, dict):
        vp = {}
    vp[engine] = profile
    attrs["vision_profile"] = vp
    conn.execute("UPDATE listings SET attributes=? WHERE id=?",
                 (json.dumps(attrs, ensure_ascii=False), listing_id))
    conn.commit()


def coverage(conn):
    """Honest vision-coverage counts for the Lab report (measured, not claimed)."""
    def c(sql):
        return conn.execute(sql).fetchone()[0]

    return {
        "gallery_photos": c("SELECT COUNT(*) FROM listing_media WHERE variant='gallery' AND local_path IS NOT NULL"),
        "analyzed_images": c("SELECT COUNT(DISTINCT media_id) FROM media_vision"),
        "vision_rows": c("SELECT COUNT(*) FROM media_vision"),
        "listings_with_vision": c("SELECT COUNT(DISTINCT listing_id) FROM media_vision"),
        "by_engine": {r["engine"]: r["n"] for r in conn.execute(
            "SELECT engine, COUNT(*) n FROM media_vision GROUP BY engine")},
    }
