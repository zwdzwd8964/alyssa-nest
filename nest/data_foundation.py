"""G9 data foundation — the unit-centric hybrid in DB terms.

Sits on top of the pure identity/hash helpers in ``normalize`` and owns the
DB-side operations the data sub-charter (§4) defines:

  * ``ensure_building_unit`` — idempotent upsert of a (building, unit) pair from a
    listing's URL/address; returns the ids and links nothing it cannot ground.
  * ``run_migration`` — the ONE-TIME offline backfill: link the ~482 existing rows
    to units/buildings, seed first/last-seen, and apply the ``is_no_fee`` honesty
    fix (False-from-tag-absence -> NULL). Additive, reversible (a pre-run backup),
    idempotent (re-running is a no-op), and logged.
  * ``write_snapshot`` — persist a capture's extracted payload with ``content_hash``
    dedup over the normalized projection; fail-soft to ``raw_only``.
  * ``coverage`` — the honest before/after numbers §4 reports (never inflated).

Honesty (I2): a field is linked/promoted only when grounded in the source; unknown
stays NULL, and an unresolvable (building, unit) is left unlinked (an honest gap,
never a fabricated one). Lineage-changing steps log to decision_log (I3/I6).
English-only (I8).
"""
from __future__ import annotations

import json

from . import normalize
from .models import utcnow_iso

# The gate marker for the one-time destructive half (the is_no_fee backfill).
_NO_FEE_MARKER = "g9_no_fee_backfilled"


def _log(conn, event_type, summary, payload=None, listing_id=None):
    conn.execute(
        "INSERT INTO decision_log (event_type, summary, listing_id, payload, created_at) "
        "VALUES (?,?,?,?,?)",
        (event_type, summary, listing_id, json.dumps(payload or {}), utcnow_iso()),
    )


# --------------------------------------------------------------------------- #
#  Entity upsert (building + unit)                                             #
# --------------------------------------------------------------------------- #
def ensure_building_unit(conn, url, address, *, name=None, neighborhood=None,
                         borough=None, lat=None, lng=None):
    """Idempotently upsert the (building, unit) for a listing and return
    ``(building_id, unit_id)``. Returns ``(None, None)`` when no building can be
    keyed (an honest unlinked gap). Fills only currently-empty building fields —
    never clobbers a known value (I2)."""
    slug = normalize.building_slug(url, address)
    if not slug:
        return (None, None)
    canon = normalize.canonical_address(address) or ""
    now = utcnow_iso()

    row = conn.execute("SELECT * FROM buildings WHERE slug = ? LIMIT 1", (slug,)).fetchone()
    if row is None:
        cur = conn.execute(
            "INSERT INTO buildings (slug, name, address, neighborhood, borough, lat, lng, "
            "amenities_json, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (slug, name or "", canon, neighborhood or "", borough or "", lat, lng, "{}", now, now),
        )
        building_id = int(cur.lastrowid)
    else:
        building_id = int(row["id"])
        fills = {}
        if (row["name"] or "") == "" and name:
            fills["name"] = name
        if (row["neighborhood"] or "") == "" and neighborhood:
            fills["neighborhood"] = neighborhood
        if row["lat"] is None and lat is not None:
            fills["lat"] = lat
        if row["lng"] is None and lng is not None:
            fills["lng"] = lng
        if fills:
            sets = ", ".join(f"{k} = ?" for k in fills) + ", updated_at = ?"
            conn.execute(f"UPDATE buildings SET {sets} WHERE id = ?",
                         list(fills.values()) + [now, building_id])

    un = normalize.unit_number(url, address) or ""
    conn.execute(
        "INSERT OR IGNORE INTO units (building_id, unit_number, created_at) VALUES (?,?,?)",
        (building_id, un, now),
    )
    urow = conn.execute(
        "SELECT id FROM units WHERE building_id = ? AND unit_number = ?", (building_id, un)
    ).fetchone()
    return (building_id, int(urow["id"]) if urow else None)


# --------------------------------------------------------------------------- #
#  One-time offline migration (§1 / sub-charter §4)                            #
# --------------------------------------------------------------------------- #
def run_migration(conn):
    """Backfill the existing rows into the hybrid model + apply the is_no_fee fix.

    Idempotent: entity linking only touches rows still lacking a ``unit_id``; the
    seen-timestamp seed only fills NULLs; the destructive is_no_fee reset runs once
    (gated by a marker). Returns a report dict of what changed."""
    linked = 0
    rows = conn.execute(
        "SELECT id, url, address, neighborhood, attributes, unit_id, "
        "first_seen_at, last_seen_at, created_at FROM listings"
    ).fetchall()
    for r in rows:
        # seed first/last-seen from created_at where unset (cheap, always safe)
        if not r["first_seen_at"] or not r["last_seen_at"]:
            conn.execute(
                "UPDATE listings SET first_seen_at = COALESCE(first_seen_at, ?), "
                "last_seen_at = COALESCE(last_seen_at, ?) WHERE id = ?",
                (r["created_at"], r["created_at"], r["id"]),
            )
        if r["unit_id"] is not None:
            continue  # already linked — idempotent skip
        try:
            attrs = json.loads(r["attributes"] or "{}")
        except (TypeError, ValueError):
            attrs = {}
        lat, lng = attrs.get("lat"), attrs.get("lng")
        _, unit_id = ensure_building_unit(
            conn, r["url"], r["address"], neighborhood=r["neighborhood"], lat=lat, lng=lng
        )
        if unit_id is not None:
            conn.execute("UPDATE listings SET unit_id = ? WHERE id = ?", (unit_id, r["id"]))
            linked += 1

    n_buildings = conn.execute("SELECT COUNT(*) c FROM buildings").fetchone()["c"]
    n_units = conn.execute("SELECT COUNT(*) c FROM units").fetchone()["c"]

    # --- the is_no_fee honesty fix (one-time, gated) ---
    no_fee_reset = 0
    marker = conn.execute(
        "SELECT value FROM settings WHERE key = ?", (_NO_FEE_MARKER,)
    ).fetchone()
    if marker is None:
        cur = conn.execute(
            "UPDATE listings SET is_no_fee = NULL "
            "WHERE is_no_fee = 0 AND source <> 'manual' "
            "AND tenant_broker_fee IS NULL AND security_deposit IS NULL "
            "AND is_rent_stabilized IS NULL"
        )
        no_fee_reset = cur.rowcount
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            (_NO_FEE_MARKER, json.dumps(utcnow_iso())),
        )
        _log(conn, "migration",
             f"G9 is_no_fee honesty fix: reset {no_fee_reset} search-stub rows "
             f"(is_no_fee=False from tag-absence) back to NULL/unknown (I2).",
             payload={"reset": no_fee_reset, "rule": "is_no_fee=0 & non-manual & no detail-verified fee"})

    _log(conn, "migration",
         f"G9 hybrid migration: linked {linked} listings to {n_units} units in "
         f"{n_buildings} buildings; seeded first/last-seen.",
         payload={"linked": linked, "buildings": n_buildings, "units": n_units})
    conn.commit()
    return {"linked": linked, "buildings": n_buildings, "units": n_units,
            "no_fee_reset": no_fee_reset, "no_fee_gated": marker is not None}


# --------------------------------------------------------------------------- #
#  Snapshot persistence (§3)                                                   #
# --------------------------------------------------------------------------- #
def write_snapshot(conn, listing_id, url, payload, parse_status="parsed"):
    """Persist one capture's extracted payload as an immutable snapshot.

    Dedup by ``content_hash`` over the normalized projection: an identical stable
    payload does NOT insert a duplicate (it only advances ``last_seen_at``); a
    changed payload mints a new snapshot (price/description versioned for free).
    ``parse_status='raw_only'`` records a capture we could not fully parse without
    dropping its data (fail-soft). Returns ``{action, snapshot_id, content_hash}``."""
    ch = normalize.content_hash(payload)
    now = utcnow_iso()
    existing = conn.execute(
        "SELECT id FROM listing_snapshots WHERE listing_id = ? AND content_hash = ? LIMIT 1",
        (listing_id, ch),
    ).fetchone()

    conn.execute(
        "UPDATE listings SET last_seen_at = ?, first_seen_at = COALESCE(first_seen_at, ?) "
        "WHERE id = ?",
        (now, now, listing_id),
    )
    if existing is not None:
        return {"action": "duplicate", "snapshot_id": int(existing["id"]), "content_hash": ch}

    cur = conn.execute(
        "INSERT INTO listing_snapshots (listing_id, captured_at, content_hash, raw_json, "
        "parse_status, created_at) VALUES (?,?,?,?,?,?)",
        (listing_id, now, ch, json.dumps(payload, ensure_ascii=False), parse_status, now),
    )
    return {"action": "inserted", "snapshot_id": int(cur.lastrowid), "content_hash": ch}


# --------------------------------------------------------------------------- #
#  Honest coverage report (§4)                                                 #
# --------------------------------------------------------------------------- #
def coverage(conn):
    """The before/after numbers §4 reports — measured, never inflated by empty rows."""
    def c(sql):
        return conn.execute(sql).fetchone()[0]

    return {
        "listings": c("SELECT COUNT(*) FROM listings"),
        "descriptions": c("SELECT COUNT(*) FROM listings WHERE TRIM(COALESCE(notes,'')) <> ''"),
        "is_no_fee_known": c("SELECT COUNT(*) FROM listings WHERE is_no_fee IS NOT NULL"),
        "is_no_fee_false": c("SELECT COUNT(*) FROM listings WHERE is_no_fee = 0"),
        "broker_fee": c("SELECT COUNT(*) FROM listings WHERE tenant_broker_fee IS NOT NULL"),
        "deposit": c("SELECT COUNT(*) FROM listings WHERE security_deposit IS NOT NULL"),
        "rent_stabilized": c("SELECT COUNT(*) FROM listings WHERE is_rent_stabilized IS NOT NULL"),
        "decisive_any": c(
            "SELECT COUNT(*) FROM listings WHERE tenant_broker_fee IS NOT NULL "
            "OR security_deposit IS NOT NULL OR is_rent_stabilized IS NOT NULL"),
        "units_linked": c("SELECT COUNT(*) FROM listings WHERE unit_id IS NOT NULL"),
        "buildings": c("SELECT COUNT(*) FROM buildings"),
        "units": c("SELECT COUNT(*) FROM units"),
        "snapshots": c("SELECT COUNT(*) FROM listing_snapshots"),
        "property_history": c("SELECT COUNT(*) FROM property_history"),
        "transit": c("SELECT COUNT(*) FROM transit_proximity"),
        "media": c("SELECT COUNT(*) FROM listing_media"),
    }


# --------------------------------------------------------------------------- #
#  Archive backfill — parse the captured detail pages into the live store      #
# --------------------------------------------------------------------------- #
# NULLABLE listing columns filled only when currently NULL (never clobbered, I2).
_FILL_IF_NULL = ("is_no_fee", "tenant_broker_fee", "security_deposit",
                 "is_rent_stabilized", "sqft", "floor")
# NOT-NULL columns filled only when the stored value is empty/zero and the parse
# supplies a grounded positive value (upgrade a missing stub, never override truth).
_FILL_IF_EMPTY = ("rent", "bedrooms", "neighborhood", "unit_type")
# Extra grounded scalars promoted into the flexible attributes bag.
_ATTR_KEYS = ("net_effective_rent", "months_free", "application_fee",
              "days_on_market", "year_built", "listing_id", "on_market_at", "unit")


def _apply_fills(conn, row, parsed):
    """Fill only-currently-empty listing fields from a parsed detail dict + fold the
    grounded extras/description/amenities into notes + attributes. Returns the set of
    columns actually changed (for honest reporting). Never clobbers a known value."""
    sets, changed = {}, []
    for col in _FILL_IF_EMPTY:
        val = parsed.get(col)
        cur = row[col] if col in row.keys() else None
        if cur in (None, "", 0, 0.0) and val not in (None, "", 0, 0.0):
            sets[col] = val
    for col in _FILL_IF_NULL:
        if row[col] is None and parsed.get(col) is not None:
            sets[col] = 1 if (col in ("is_no_fee", "is_rent_stabilized") and parsed[col]) \
                else (0 if col in ("is_no_fee", "is_rent_stabilized") else parsed[col])
    # description -> notes (fill when empty); the #1 brain fuel
    if not (row["notes"] or "").strip() and parsed.get("description"):
        sets["notes"] = parsed["description"]

    # attributes bag: lat/lng/amenities + grounded extras (fill-if-absent)
    try:
        attrs = json.loads(row["attributes"] or "{}")
    except (TypeError, ValueError):
        attrs = {}
    before = json.dumps(attrs, sort_keys=True)
    if parsed.get("lat") is not None and attrs.get("lat") is None:
        attrs["lat"], attrs["lng"] = parsed["lat"], parsed.get("lng")
    if parsed.get("amenities") and not attrs.get("amenities"):
        attrs["amenities"] = parsed["amenities"]
    if parsed.get("baths") is not None and attrs.get("baths") is None:
        attrs["baths"] = parsed["baths"]
    for k in _ATTR_KEYS:
        if parsed.get(k) is not None and attrs.get(k) is None:
            attrs[k] = parsed[k]
    if json.dumps(attrs, sort_keys=True) != before:
        sets["attributes"] = json.dumps(attrs, ensure_ascii=False)

    if sets:
        cols = ", ".join(f"{k} = ?" for k in sets)
        conn.execute(f"UPDATE listings SET {cols} WHERE id = ?",
                     list(sets.values()) + [row["id"]])
        changed = [k for k in sets if k != "attributes"]
        if "attributes" in sets:
            changed.append("attributes")
    return changed


def _seed_blocks(conn, listing_id, building_id, unit_id, blocks):
    """Insert grounded property-history / transit / media rows (idempotent via the
    tables' UNIQUE constraints). Counts what was newly added."""
    added = {"history": 0, "transit": 0, "media": 0}
    now = utcnow_iso()
    for ev in blocks.get("property_history", []) or []:
        if unit_id is None:
            break
        cur = conn.execute(
            "INSERT OR IGNORE INTO property_history (unit_id, event_date, event_type, price, "
            "source_listing_ref, created_at) VALUES (?,?,?,?,?,?)",
            (unit_id, ev.get("event_date"), ev.get("event_type") or "", ev.get("price"),
             ev.get("source_listing_ref") or "", now))
        added["history"] += cur.rowcount
    for t in blocks.get("transit", []) or []:
        if building_id is None:
            break
        cur = conn.execute(
            "INSERT OR IGNORE INTO transit_proximity (building_id, lines, station, distance_text, "
            "distance_feet, created_at) VALUES (?,?,?,?,?,?)",
            (building_id, t.get("lines") or "", t.get("station") or "", t.get("distance_text") or "",
             t.get("distance_feet"), now))
        added["transit"] += cur.rowcount
    for m in blocks.get("media", []) or []:
        cur = conn.execute(
            "INSERT OR IGNORE INTO listing_media (listing_id, source_url, variant, position, "
            "download_status, created_at) VALUES (?,?,?,?,?,?)",
            (listing_id, m.get("source_url"), m.get("variant") or "", m.get("position"),
             "pending", now))
        added["media"] += cur.rowcount
    return added


def ingest_detail(conn, url, html, listing_id=None):
    """Parse ONE captured StreetEasy detail page and fold its grounded fields into
    the live store: match/create the listing, link its (building, unit), fill NULLs
    (never clobber), seed property-history / transit / media rows, and write an
    immutable snapshot. The shared per-page path behind both the archive backfill and
    the live capture route (§3). Returns a per-page result dict.

    Honesty (I2): only grounded values are written; a page it cannot read is stored
    as a ``raw_only`` snapshot rather than dropped. Idempotent (fill-if-null +
    content_hash dedup + UNIQUE block rows)."""
    from .sources import se_detail

    parsed = se_detail.parse_detail(html or "", url or "")
    clean = (url or "").split("?")[0]
    key_url = parsed.get("url") or clean

    if listing_id is not None:
        row = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
    else:
        row = conn.execute("SELECT * FROM listings WHERE url = ? ORDER BY id LIMIT 1",
                           (key_url,)).fetchone()
    created = False
    if row is None:
        cur = conn.execute(
            "INSERT INTO listings (address, source, url, status, created_at, first_seen_at, "
            "last_seen_at, bedrooms, rent) VALUES (?,?,?,?,?,?,?,?,?)",
            (parsed.get("address") or "", "streeteasy", key_url, "active",
             utcnow_iso(), utcnow_iso(), utcnow_iso(), parsed.get("bedrooms") or 0,
             parsed.get("rent") or 0))
        row = conn.execute("SELECT * FROM listings WHERE id = ?", (int(cur.lastrowid),)).fetchone()
        created = True
    lid = int(row["id"])

    building_id, unit_id = ensure_building_unit(
        conn, key_url, parsed.get("address"), neighborhood=parsed.get("neighborhood"),
        lat=parsed.get("lat"), lng=parsed.get("lng"))
    if unit_id is not None and row["unit_id"] is None:
        conn.execute("UPDATE listings SET unit_id = ? WHERE id = ?", (unit_id, lid))

    changed = _apply_fills(conn, row, parsed)
    added = _seed_blocks(conn, lid, building_id, unit_id, parsed.get("_blocks") or {})

    payload = {k: v for k, v in parsed.items() if not k.startswith("_")}
    payload["_blocks"] = parsed.get("_blocks")
    snap = write_snapshot(conn, lid, key_url, payload,
                          parse_status=parsed.get("_parse_status") or "parsed")

    return {"listing_id": lid, "created": created, "changed": changed,
            "raw_only": parsed.get("_parse_status") == "raw_only",
            "snapshot": snap["action"], "blocks": added}


def backfill_from_archive(conn, capture_files):
    """Parse every captured DETAIL page in ``capture_files`` (raw {url,title,kind,html}
    JSON paths) into the live store via ``ingest_detail``. Non-detail / unreadable
    pages are skipped (fail-soft). Idempotent. Returns a tally. Honesty (I2): only
    grounded values are written; coverage is measured, never inflated."""
    import json as _json
    import re as _re

    detail_re = _re.compile(r"/building/[^/?#]+/[^/?#]+|/rental/\d+")
    tally = {"pages": 0, "detail": 0, "matched": 0, "created": 0, "filled": 0,
             "raw_only": 0, "snapshots_new": 0, "snapshots_dup": 0,
             "history": 0, "transit": 0, "media": 0, "fields_filled": {}}

    for path in capture_files:
        tally["pages"] += 1
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                cap = _json.load(f)
        except Exception:
            continue
        url = cap.get("url") or ""
        if not detail_re.search(url.split("?")[0]):
            continue
        tally["detail"] += 1
        res = ingest_detail(conn, url, cap.get("html") or "")
        tally["created" if res["created"] else "matched"] += 1
        if res["raw_only"]:
            tally["raw_only"] += 1
        if res["changed"]:
            tally["filled"] += 1
            for k in res["changed"]:
                tally["fields_filled"][k] = tally["fields_filled"].get(k, 0) + 1
        tally["snapshots_new" if res["snapshot"] == "inserted" else "snapshots_dup"] += 1
        for b in ("history", "transit", "media"):
            tally[b] += res["blocks"][b]

    _log(conn, "backfill",
         f"G9 archive backfill: {tally['detail']} detail pages -> {tally['filled']} listings filled, "
         f"{tally['history']} history + {tally['transit']} transit + {tally['media']} media rows, "
         f"{tally['snapshots_new']} snapshots.", payload=tally)
    conn.commit()
    return tally
