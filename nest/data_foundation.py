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
  * G15.3 ``derive_fills`` / ``apply_derived_signals`` / ``run_g15_3_migration`` —
    turn evidence the store ALREADY holds (the amenity list, the building's nearest
    subway station, the application fee parked in attributes) into the scorer's
    signals, fill-only, with provenance; plus the one-time re-link of listings filed
    under a fake "rental" unit.

Honesty (I2): a field is linked/promoted only when grounded in the source; unknown
stays NULL, and an unresolvable (building, unit) is left unlinked (an honest gap,
never a fabricated one). Lineage-changing steps log to decision_log (I3/I6).
English-only (I8).
"""
from __future__ import annotations

import json
import math
import re
from fractions import Fraction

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
# G15.3: application_fee joins them — the move-in cost (nyc_rules.upfront_cost) reads
# the COLUMN, which detail ingest used to leave NULL while parking the grounded value
# in attributes only. It stays in _ATTR_KEYS too, for readers of the attribute.
_FILL_IF_NULL = ("is_no_fee", "tenant_broker_fee", "security_deposit",
                 "is_rent_stabilized", "sqft", "floor", "application_fee")
# NOT-NULL columns filled only when the stored value is empty/zero and the parse
# supplies a grounded positive value (upgrade a missing stub, never override truth).
_FILL_IF_EMPTY = ("rent", "bedrooms", "neighborhood", "unit_type")
# Extra grounded scalars promoted into the flexible attributes bag. G15.3: plus the
# schedule's other REQUIRED move-in lines (nyc_rules.upfront_cost counts them).
_ATTR_KEYS = ("net_effective_rent", "months_free", "application_fee",
              "days_on_market", "year_built", "listing_id", "on_market_at", "unit",
              "other_move_in_fees")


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
    # G15.3: now that the amenities / fee are filled and the building's transit rows
    # exist, derive the scorer's signals for THIS listing (fill-only, with provenance).
    # Reported apart from ``changed`` (those are parsed fields; these are derived ones).
    derived = apply_derived_signals(conn, lid)

    payload = {k: v for k, v in parsed.items() if not k.startswith("_")}
    payload["_blocks"] = parsed.get("_blocks")
    snap = write_snapshot(conn, lid, key_url, payload,
                          parse_status=parsed.get("_parse_status") or "parsed")

    return {"listing_id": lid, "created": created, "changed": changed,
            "derived": derived,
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
             "history": 0, "transit": 0, "media": 0, "fields_filled": {},
             "signals_derived": {}}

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
        for k in res.get("derived") or []:
            tally["signals_derived"][k] = tally["signals_derived"].get(k, 0) + 1
        tally["snapshots_new" if res["snapshot"] == "inserted" else "snapshots_dup"] += 1
        for b in ("history", "transit", "media"):
            tally[b] += res["blocks"][b]

    _log(conn, "backfill",
         f"G9 archive backfill: {tally['detail']} detail pages -> {tally['filled']} listings filled, "
         f"{tally['history']} history + {tally['transit']} transit + {tally['media']} media rows, "
         f"{tally['snapshots_new']} snapshots.", payload=tally)
    conn.commit()
    return tally


# --------------------------------------------------------------------------- #
#  G15.3 — scoring signals from evidence the store ALREADY holds               #
# --------------------------------------------------------------------------- #
# 615 of 619 listings knew only 1 of 9 scoring factors (within-budget), yet detail
# captures had already stored the amenity list, the building's nearest subway
# stations and the application fee — none of it reached the scorer. The rules below
# are the Human's decision (2026-09-29): POSITIVE evidence only, FILL-ONLY (a known
# value is never overwritten, I2), and every fill leaves an auditable provenance
# entry under attributes['derived'] (I5). The rules are PURE functions so they are
# unit-testable; ``apply_derived_signals`` is the one DB path shared by the startup
# migration and detail ingest.

# The gate marker for the one-time startup pass (mirrors _NO_FEE_MARKER above).
G15_3_MARKER = "g15_3_signals_derived"
# Written (in the SAME transaction) when the pass changed anything; the caller clears
# it only once the follow-up rescore succeeded, so a crash between the two retries the
# rescore on the next start instead of leaving stale scores behind.
G15_3_RESCORE_PENDING = "g15_3_rescore_pending"

# Walking model for the STRAIGHT-LINE station distance StreetEasy publishes: 3 mph
# (264 ft/min) with a 1.25 street-grid detour factor, rounded UP — so 10 min is
# exactly 2112 straight-line feet. An ESTIMATE, and labelled as one wherever shown.
WALK_FT_PER_MIN = 264
WALK_DETOUR = Fraction(5, 4)
WALK_RULE = "ceil(ft*1.25/264)"

# Every target a derivation may fill (the report keys, in a stable order).
DERIVED_TARGETS = ("walkup_or_elevator", "laundry", "dishwasher", "subway_walk_min",
                   "nearest_subway", "subway_lines", "application_fee")


def _amenity_token(label):
    """'Washer/Dryer' / 'washer-dryer' / 'washer_dryer' -> 'washer_dryer'."""
    return re.sub(r"[^a-z0-9]+", "_", str(label).strip().lower()).strip("_")


def amenity_signals(amenities):
    """PURE: map a StreetEasy amenity list to the scorer signals it POSITIVELY evidences.

    Returns ``{target: (value, evidence_slug)}``:
      elevator      -> walkup_or_elevator = 'elevator'
      washer_dryer  -> laundry = 'in_unit'      (wins over the building-level slug)
      laundry       -> laundry = 'in_building'
      dishwasher    -> dishwasher = True
    Exact slugs only (never a substring, so no 'no_elevator' can ever read as one).
    The ABSENCE of a slug yields nothing — an amenity list can be partial, so a missing
    'elevator' is unknown, never 'walkup' (I2)."""
    if not isinstance(amenities, (list, tuple)):
        return {}
    toks = {_amenity_token(a) for a in amenities if isinstance(a, str)}
    out = {}
    if "elevator" in toks:
        out["walkup_or_elevator"] = ("elevator", "elevator")
    if "washer_dryer" in toks:
        out["laundry"] = ("in_unit", "washer_dryer")
    elif "laundry" in toks:
        out["laundry"] = ("in_building", "laundry")
    if "dishwasher" in toks:
        out["dishwasher"] = (True, "dishwasher")
    return out


def walk_minutes(distance_feet):
    """PURE: estimated walk minutes for a straight-line station distance in feet,
    ``ceil(ft * 1.25 / 264)``, computed in exact rational arithmetic so the 10-minute
    boundary is exact (2112 ft -> 10, 2113 ft -> 11; no float drift). None for a
    missing, boolean, non-numeric, non-finite or negative distance — never a guess."""
    if distance_feet is None or isinstance(distance_feet, bool):
        return None
    try:
        ft = Fraction(str(distance_feet).strip())
    except (ValueError, ZeroDivisionError):
        return None
    if ft < 0:
        return None
    return math.ceil(ft * WALK_DETOUR / WALK_FT_PER_MIN)


def _unknown_cat(val):
    """The unknown sentinel for the walkup/laundry category columns."""
    return val is None or str(val).strip() in ("", "unknown")


def _blank(val):
    return val is None or (isinstance(val, str) and val.strip() == "")


def _fee_number(val):
    """A grounded, non-negative money amount from the attributes bag, else None."""
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) and num >= 0 else None


def derive_fills(cols, attrs, station=None):
    """PURE: decide the fill-only updates for ONE listing.

    ``cols`` holds the listing's current columns (walkup_or_elevator, laundry,
    nearest_subway, subway_lines, application_fee); ``attrs`` is its attributes bag;
    ``station`` is its building's NEAREST transit row ``{station, lines,
    distance_feet}`` or None. Returns ``(col_sets, attr_sets, provenance)``. Only a
    currently-UNKNOWN target is filled — a known value (including a known negative
    such as 'walkup' or dishwasher=False) is never overwritten (I2) — and every fill
    has a provenance entry, keyed by target, for attributes['derived'] (I5)."""
    attrs = attrs if isinstance(attrs, dict) else {}
    col_sets, attr_sets, prov = {}, {}, {}

    amen = amenity_signals(attrs.get("amenities"))
    for col in ("walkup_or_elevator", "laundry"):
        if col in amen and _unknown_cat(cols.get(col)):
            value, evidence = amen[col]
            col_sets[col] = value
            prov[col] = {"from": "amenities", "evidence": evidence, "value": value}
    if "dishwasher" in amen and attrs.get("dishwasher") is None:
        attr_sets["dishwasher"] = True
        prov["dishwasher"] = {"from": "amenities", "evidence": "dishwasher", "value": True}

    minutes = walk_minutes((station or {}).get("distance_feet"))
    if station and minutes is not None:
        name = (station.get("station") or "").strip()
        lines = (station.get("lines") or "").strip()
        basis = {"from": "transit_proximity", "station": name, "lines": lines,
                 "distance_feet": station.get("distance_feet")}
        if _blank(attrs.get("subway_walk_min")):
            attr_sets["subway_walk_min"] = minutes
            prov["subway_walk_min"] = {**basis, "rule": WALK_RULE, "value": minutes,
                                       "estimate": True}
        # The station name + its lines are one fact: fill them as a coherent pair, and a
        # lone blank half only when the known half already names this same station.
        cur_name = (cols.get("nearest_subway") or "").strip()
        cur_lines = (cols.get("subway_lines") or "").strip()
        if name and not cur_name and (not cur_lines or cur_lines == lines):
            col_sets["nearest_subway"] = name
            prov["nearest_subway"] = {**basis, "value": name}
        if lines and not cur_lines and (not cur_name or cur_name == name):
            col_sets["subway_lines"] = lines
            prov["subway_lines"] = {**basis, "value": lines}

    fee = _fee_number(attrs.get("application_fee"))
    if fee is not None and cols.get("application_fee") is None:
        col_sets["application_fee"] = fee
        prov["application_fee"] = {"from": "attributes.application_fee", "value": fee,
                                   "estimate": False}
    return col_sets, attr_sets, prov


def _load_attrs(raw):
    """Parse an attributes JSON cell; None when it is not a JSON object (so a caller
    never rewrites — and thereby destroys — a bag it could not read)."""
    try:
        val = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return None
    return val if isinstance(val, dict) else None


def nearest_station(conn, unit_id):
    """The NEAREST transit row (by straight-line feet) of the building a unit sits in,
    as ``{station, lines, distance_feet}``; None when the unit/building has no transit
    row with a distance. Ties break deterministically (station, lines, id)."""
    if unit_id is None:
        return None
    row = conn.execute(
        "SELECT t.station, t.lines, t.distance_feet FROM transit_proximity t "
        "JOIN units u ON u.building_id = t.building_id "
        "WHERE u.id = ? AND t.distance_feet IS NOT NULL "
        "ORDER BY t.distance_feet ASC, t.station ASC, t.lines ASC, t.id ASC LIMIT 1",
        (unit_id,),
    ).fetchone()
    return dict(row) if row is not None else None


def apply_derived_signals(conn, listing_id):
    """Apply ``derive_fills`` to ONE stored listing — the single DB path shared by the
    startup migration and detail ingest. The building comes from listings.unit_id ->
    units.building_id. Writes only when something is filled (merging provenance into
    attributes['derived']) and returns the sorted filled targets; ``[]`` means nothing
    to do, which is what makes every caller idempotent. A listing whose attributes
    cell is unreadable is skipped rather than rewritten."""
    row = conn.execute(
        "SELECT id, unit_id, walkup_or_elevator, laundry, nearest_subway, subway_lines, "
        "application_fee, attributes FROM listings WHERE id = ?", (listing_id,),
    ).fetchone()
    if row is None:
        return []
    attrs = _load_attrs(row["attributes"])
    if attrs is None:
        return []
    col_sets, attr_sets, prov = derive_fills(dict(row), attrs,
                                             nearest_station(conn, row["unit_id"]))
    if not prov:
        return []
    new_attrs = dict(attrs)
    new_attrs.update(attr_sets)
    derived = dict(attrs["derived"]) if isinstance(attrs.get("derived"), dict) else {}
    derived.update(prov)                     # a re-derived target replaces its stale entry
    new_attrs["derived"] = derived
    sets = dict(col_sets)
    sets["attributes"] = json.dumps(new_attrs, ensure_ascii=False)
    cols = ", ".join(f"{k} = ?" for k in sets)
    conn.execute(f"UPDATE listings SET {cols} WHERE id = ?",
                 list(sets.values()) + [listing_id])
    return sorted(prov)


def _history_key(ev):
    """Normalized identity of a property-history event (the UNIQUE columns)."""
    price = ev.get("price")
    try:
        price = None if price is None else float(price)
    except (TypeError, ValueError):
        pass
    return (ev.get("event_date"), ev.get("event_type") or "", price,
            ev.get("source_listing_ref") or "")


def _snapshot_history_keys(conn, listing_id):
    """The property-history events a listing's OWN captures seeded (read back from its
    immutable snapshots' ``_blocks``) — the grounded attribution of a history row."""
    keys = set()
    for (raw,) in conn.execute(
            "SELECT raw_json FROM listing_snapshots WHERE listing_id = ?", (listing_id,)):
        try:
            blocks = (json.loads(raw or "{}") or {}).get("_blocks") or {}
        except (TypeError, ValueError, AttributeError):
            continue
        for ev in (blocks.get("property_history") or []) if isinstance(blocks, dict) else []:
            if isinstance(ev, dict):
                keys.add(_history_key(ev))
    return keys


def _copy_history_row(conn, unit_id, ev):
    """COPY one history row onto ``unit_id`` unless an identical row is already there.
    NULL-safe (``IS``): SQLite's UNIQUE treats NULLs as distinct, so a bare INSERT OR
    IGNORE could duplicate a row with a NULL date/price. Returns 1 if inserted."""
    exists = conn.execute(
        "SELECT 1 FROM property_history WHERE unit_id = ? AND event_date IS ? AND "
        "event_type IS ? AND price IS ? AND source_listing_ref IS ? LIMIT 1",
        (unit_id, ev["event_date"], ev["event_type"], ev["price"], ev["source_listing_ref"]),
    ).fetchone()
    if exists is not None:
        return 0
    cur = conn.execute(
        "INSERT OR IGNORE INTO property_history (unit_id, event_date, event_type, price, "
        "source_listing_ref, created_at) VALUES (?,?,?,?,?,?)",
        (unit_id, ev["event_date"], ev["event_type"], ev["price"], ev["source_listing_ref"],
         utcnow_iso()),
    )
    return cur.rowcount


def relink_route_keyword_units(conn):
    """G15.3: move listings off the fake route-keyword units the old ``unit_number``
    minted (``/building/<slug>/rental/<id>`` -> unit 'rental') onto their real unit.

    The real unit is re-derived with the FIXED normalizer through the same
    ``ensure_building_unit`` path every other listing took (the address '#4D' suffix,
    else the building's '' whole-building unit). Append-only (I6): the fake unit rows
    and their property history are KEPT; history is COPIED to the real unit — all of it
    when every listing on the fake unit resolves to one real unit, otherwise only the
    events a listing's own snapshots prove it seeded (an unattributable row stays put
    and is counted). Returns ``{relinked, history_copied, history_unattributed}``."""
    segs = sorted(normalize.ROUTE_SEGMENTS)
    fakes = conn.execute(
        f"SELECT id FROM units WHERE unit_number IN ({','.join('?' for _ in segs)}) "
        "ORDER BY id", segs,
    ).fetchall()
    relinked, copied, unattributed = [], 0, 0
    for fake in fakes:
        fid = int(fake["id"])
        members = conn.execute(
            "SELECT id, url, address, neighborhood, attributes FROM listings "
            "WHERE unit_id = ? ORDER BY id", (fid,)).fetchall()
        target = {}
        for m in members:
            attrs = _load_attrs(m["attributes"]) or {}
            _, uid = ensure_building_unit(conn, m["url"], m["address"],
                                          neighborhood=m["neighborhood"],
                                          lat=attrs.get("lat"), lng=attrs.get("lng"))
            if uid is None or uid == fid:
                continue                     # cannot re-key honestly — leave it, never guess
            conn.execute("UPDATE listings SET unit_id = ? WHERE id = ?", (uid, m["id"]))
            target[int(m["id"])] = uid
            relinked.append({"listing_id": int(m["id"]), "from_unit": fid, "to_unit": uid})
        history = [dict(r) for r in conn.execute(
            "SELECT event_date, event_type, price, source_listing_ref FROM property_history "
            "WHERE unit_id = ? ORDER BY id", (fid,))]
        if not history or not target:
            continue
        if len(set(target.values())) == 1 and len(target) == len(members):
            dest = next(iter(target.values()))
            for ev in history:
                copied += _copy_history_row(conn, dest, ev)
            continue
        placed = set()
        for lid, uid in target.items():
            mine = _snapshot_history_keys(conn, lid)
            for i, ev in enumerate(history):
                if _history_key(ev) in mine:
                    copied += _copy_history_row(conn, uid, ev)
                    placed.add(i)
        unattributed += len(history) - len(placed)
    return {"relinked": relinked, "history_copied": copied,
            "history_unattributed": unattributed}


def fix_route_unit_attributes(conn):
    """G15.3: a detail parse through the old normalizer also stored the route keyword
    as ``attributes['unit']`` ('rental') — and dedup reads two equal unit tokens as
    POSITIVE same-apartment evidence, so 'rental' == 'rental' could fold two different
    apartments. That value was fabricated by a bug, so it is CORRECTED rather than kept
    as 'known': re-derived with the fixed normalizer, or removed when the page expresses
    no unit. The old value stays in attributes['derived']['unit'] and in the decision
    log (I6). Returns the corrected listing ids."""
    fixed = []
    for r in conn.execute(
            "SELECT id, url, address, attributes FROM listings "
            "WHERE attributes LIKE '%\"unit\"%' ORDER BY id").fetchall():
        attrs = _load_attrs(r["attributes"])
        if attrs is None:
            continue
        old = attrs.get("unit")
        if not isinstance(old, str) or old.strip().lower() not in normalize.ROUTE_SEGMENTS:
            continue
        new = normalize.unit_number(r["url"], r["address"])
        if new:
            attrs["unit"] = new
        else:
            attrs.pop("unit", None)
        derived = dict(attrs["derived"]) if isinstance(attrs.get("derived"), dict) else {}
        derived["unit"] = {"from": "url/address", "rule": "a route keyword is not a unit",
                           "corrected_from": old, "value": new}
        attrs["derived"] = derived
        conn.execute("UPDATE listings SET attributes = ? WHERE id = ?",
                     (json.dumps(attrs, ensure_ascii=False), r["id"]))
        fixed.append(int(r["id"]))
    return fixed


def run_g15_3_migration(conn, force=False, backup=None):
    """G15.3 — the ONE-TIME startup pass, gated by a settings marker (the
    ``_NO_FEE_MARKER`` pattern): (1) re-link listings off fake route-keyword units and
    copy their history, (2) correct a fabricated route-keyword unit attribute, (3)
    derive the scorer's signals for every listing. Fill-only and idempotent (a forced
    re-run changes nothing); ONE transaction — a failure rolls back and leaves the
    marker unset, so the next start retries. Logs one decision_log 'migration' entry
    with the counts and sets G15_3_RESCORE_PENDING when anything changed (the caller
    rescores). Returns a report dict; ``{"gated": True, ...}`` once already applied.

    ``backup`` is the pre-migration safety copy the startup step took
    (``services.backup_database``: {path, bytes, ...}) or None; its path and size are
    recorded in the decision_log entry so the Human can find it (I5/I6)."""
    marker = conn.execute("SELECT value FROM settings WHERE key = ?",
                          (G15_3_MARKER,)).fetchone()
    if marker is not None and not force:
        return {"gated": True, "changed": 0}
    try:
        relink = relink_route_keyword_units(conn)
        unit_attr_fixed = fix_route_unit_attributes(conn)
        signals = {t: [] for t in DERIVED_TARGETS}
        touched = set()
        for (lid,) in conn.execute("SELECT id FROM listings ORDER BY id").fetchall():
            for target in apply_derived_signals(conn, lid):
                signals.setdefault(target, []).append(lid)
                touched.add(lid)
        counts = {t: len(ids) for t, ids in signals.items()}
        changed = len(relink["relinked"]) + len(unit_attr_fixed) + len(touched)

        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                     (G15_3_MARKER, json.dumps(utcnow_iso())))
        if changed:
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                         (G15_3_RESCORE_PENDING, json.dumps(True)))
        _log(conn, "migration",
             f"G15.3 derived signals: {len(touched)} listings gained data (elevator "
             f"{counts['walkup_or_elevator']}, laundry {counts['laundry']}, dishwasher "
             f"{counts['dishwasher']}, subway walk {counts['subway_walk_min']} "
             f"[estimate, {WALK_RULE}], application fee {counts['application_fee']}); "
             f"re-linked {len(relink['relinked'])} listings off fake route-keyword units "
             f"(copied {relink['history_copied']} history rows); corrected "
             f"{len(unit_attr_fixed)} fabricated unit attributes. Fill-only (I2)."
             + (f" Safety backup first: {backup['path']} ({backup['bytes']:,} bytes)."
                if backup else ""),
             payload={"counts": counts, "listings_changed": len(touched),
                      "listing_ids": {t: ids for t, ids in signals.items() if ids},
                      "relinked": relink["relinked"],
                      "history_copied": relink["history_copied"],
                      "history_unattributed": relink["history_unattributed"],
                      "unit_attr_fixed": unit_attr_fixed,
                      "walk_rule": WALK_RULE, "forced": bool(force),
                      "backup": dict(backup) if backup else None})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"gated": False, "changed": changed, "counts": counts,
            "listings_changed": len(touched), "relinked": relink["relinked"],
            "history_copied": relink["history_copied"],
            "history_unattributed": relink["history_unattributed"],
            "unit_attr_fixed": unit_attr_fixed}
