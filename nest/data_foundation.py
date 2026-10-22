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
  * G18 ``apply_note_evidence`` / ``apply_mta_estimate`` / ``run_g18_migration`` —
    write what the listing's own description states (and the subway walk estimated
    from its map position) under the source-strength ladder, the currency rule and the
    human lock every writer here honours (``human_locked``).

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
from .enrichment import note_evidence as _ne
from .enrichment import photo_evidence as _pe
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
# G16: coordinates this close are the same building (dedup.GEO_SAME_M uses the same).
GEO_SAME_BUILDING_M = 30.0
# G16: a provisional unit's number starts with this, so it can never equal a real one.
PROVISIONAL_PREFIX = "~"


def resolve_merged(conn, table, row_id):
    """Follow ``merged_into`` from a building or unit to the row that survived the
    merge (a merged row is kept, I6, but nothing new is filed under it)."""
    seen = set()
    while row_id is not None and row_id not in seen:
        seen.add(row_id)
        row = conn.execute(f"SELECT merged_into FROM {table} WHERE id = ?", (row_id,)).fetchone()
        if row is None or row["merged_into"] is None:
            return row_id
        row_id = int(row["merged_into"])
    return row_id


def _metres(lat1, lng1, lat2, lng2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    x = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371000.0 * math.asin(math.sqrt(x))


def _same_address_nearby(conn, ident, lat, lng):
    """A live building whose identity address is ``ident`` and whose coordinates are
    within GEO_SAME_BUILDING_M of (lat, lng) — the only way a listing of UNKNOWN
    locality may join an existing building (an address alone never does)."""
    if not ident or lat is None or lng is None:
        return None
    first = ident.split()[0]
    for row in conn.execute(
            "SELECT id, address, lat, lng FROM buildings WHERE merged_into IS NULL "
            "AND lat IS NOT NULL AND lng IS NOT NULL AND address LIKE ? ORDER BY id",
            (first + "%",)):
        if normalize.identity_address(row["address"]) == ident and \
                _metres(lat, lng, row["lat"], row["lng"]) <= GEO_SAME_BUILDING_M:
            return int(row["id"])
    return None


def _find_building(conn, slug, key, ident, lat, lng, slug_from_url=True):
    """The live building for a listing: by natural key (identity address + locality)
    first, then by a slug it was seen under, then — locality unknown — by the same
    address with agreeing coordinates. None when nothing grounds a match.

    A StreetEasy URL slug is StreetEasy's own building identity and is trusted. A slug
    made from the address (no URL) is only a spelling of the street line, so it is never
    used to find a building: without a locality, only agreeing coordinates join one."""
    if key:
        row = conn.execute("SELECT id FROM buildings WHERE address_key = ? AND merged_into IS NULL "
                           "LIMIT 1", (key,)).fetchone()
        if row is not None:
            return int(row["id"])
    if slug and slug_from_url:
        row = conn.execute("SELECT building_id FROM building_aliases WHERE slug = ?",
                           (slug,)).fetchone()
        if row is None:
            row = conn.execute("SELECT id AS building_id FROM buildings WHERE slug = ? "
                               "ORDER BY id LIMIT 1", (slug,)).fetchone()
        if row is not None:
            bid = resolve_merged(conn, "buildings", int(row["building_id"]))
            held = conn.execute("SELECT address_key FROM buildings WHERE id = ?", (bid,)).fetchone()
            # A slug seen under a different keyed address is not this building (the key wins).
            if not key or held is None or held["address_key"] in ("", key):
                return bid
    if not key:
        return _same_address_nearby(conn, ident, lat, lng)
    return None


def fill_building(conn, building_id, url, *, neighborhood=None, lat=None, lng=None):
    """Fill a building's EMPTY neighborhood / coordinates (never clobber, I2) and record the
    StreetEasy slug of ``url`` as one of its aliases."""
    now = utcnow_iso()
    row = conn.execute("SELECT neighborhood, lat, lng FROM buildings WHERE id = ?",
                       (building_id,)).fetchone()
    if row is None:
        return
    fills = {}
    if not (row["neighborhood"] or "") and neighborhood:
        fills["neighborhood"] = neighborhood
    if row["lat"] is None and lat is not None and lng is not None:
        fills["lat"], fills["lng"] = lat, lng
    if fills:
        sets = ", ".join(f"{k} = ?" for k in fills) + ", updated_at = ?"
        conn.execute(f"UPDATE buildings SET {sets} WHERE id = ?", list(fills.values()) + [now, building_id])
    if url and re.search(r"/building/[^/?#]+|/rental/\d+", str(url)):
        slug = normalize.building_slug(url)
        if slug:
            conn.execute("INSERT OR IGNORE INTO building_aliases (slug, building_id, created_at) "
                         "VALUES (?,?,?)", (slug, building_id, now))


def ensure_building_unit(conn, url, address, *, name=None, neighborhood=None,
                         borough=None, lat=None, lng=None, listing_id=None, se_id=None):
    """Idempotently upsert the (building, unit) for a listing and return
    ``(building_id, unit_id)``. Returns ``(None, None)`` when no building can be
    keyed (an honest unlinked gap). Fills only currently-empty building fields —
    never clobbers a known value (I2).

    G16: a building is identified by its natural key — identity address + locality
    (``normalize.address_key``) — and every URL slug it was seen under is kept as an
    alias, so ``/building/<slug>/...`` and ``/rental/<id>`` pages of one building meet.
    A listing whose address carries no unit number gets its OWN provisional unit
    (``~<StreetEasy listing id>`` or ``~L<listing id>``), never one unit shared by every
    such listing in the building; a person links it to a real unit later. Only when the
    caller passes no listing context does it fall back to the building's '' unit."""
    slug = normalize.building_slug(url, address)
    if not slug:
        return (None, None)
    canon = normalize.canonical_address(address) or ""
    ident = normalize.identity_address(address) or ""
    loc = normalize.locality(url, neighborhood)
    key = normalize.address_key(address, loc)
    now = utcnow_iso()

    slug_from_url = bool(url and re.search(r"/building/[^/?#]+|/rental/\d+", str(url)))
    building_id = _find_building(conn, slug, key, ident, lat, lng, slug_from_url=slug_from_url)
    if building_id is None:
        cur = conn.execute(
            "INSERT INTO buildings (slug, name, address, neighborhood, borough, lat, lng, "
            "amenities_json, locality, address_key, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (slug, name or "", canon, neighborhood or "", borough or "", lat, lng, "{}",
             loc if key else "", key, now, now),
        )
        building_id = int(cur.lastrowid)
    else:
        row = conn.execute("SELECT * FROM buildings WHERE id = ?", (building_id,)).fetchone()
        fills = {}
        if (row["name"] or "") == "" and name:
            fills["name"] = name
        if (row["neighborhood"] or "") == "" and neighborhood:
            fills["neighborhood"] = neighborhood
        if row["lat"] is None and lat is not None:
            fills["lat"] = lat
        if row["lng"] is None and lng is not None:
            fills["lng"] = lng
        if (row["address_key"] or "") == "" and key and conn.execute(
                "SELECT 1 FROM buildings WHERE address_key = ? AND merged_into IS NULL",
                (key,)).fetchone() is None:
            fills["address_key"], fills["locality"] = key, loc
        if fills:
            sets = ", ".join(f"{k} = ?" for k in fills) + ", updated_at = ?"
            conn.execute(f"UPDATE buildings SET {sets} WHERE id = ?",
                         list(fills.values()) + [now, building_id])
    if slug_from_url:
        conn.execute("INSERT OR IGNORE INTO building_aliases (slug, building_id, created_at) "
                     "VALUES (?,?,?)", (slug, building_id, now))

    un = normalize.unit_number(url, address) or ""
    provisional = 0
    if not un:
        ref = se_id or (f"L{int(listing_id)}" if listing_id is not None else None)
        if ref is not None:
            un, provisional = PROVISIONAL_PREFIX + str(ref), 1
    conn.execute(
        "INSERT OR IGNORE INTO units (building_id, unit_number, provisional, created_at) "
        "VALUES (?,?,?,?)",
        (building_id, un, provisional, now),
    )
    urow = conn.execute(
        "SELECT id FROM units WHERE building_id = ? AND unit_number = ?", (building_id, un)
    ).fetchone()
    if urow is None:
        return (building_id, None)
    return (building_id, resolve_merged(conn, "units", int(urow["id"])))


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
def write_snapshot(conn, listing_id, url, payload, parse_status="parsed", stamp_seen=True):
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

    if stamp_seen:
        # G16: only a page a person just loaded moves the seen times; the archive backfill
        # replays OLD pages, and the relist check reads these times.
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


def record_capture(conn, listing_id, url, page_kind, observed=None, changes=None,
                   captured_at=None):
    """G16: the bookkeeping EVERY live capture of a listing shares, search pages included
    (before G16 only detail pages were stamped or linked):

    * seen times — ``first_seen_at`` set once, ``last_seen_at`` moved to this capture;
    * the StreetEasy listing ID, filled from the capture URL or the row's attributes;
    * a (building, unit) link for a row that has none (a provisional unit when the
      address carries no unit number);
    * one append-only ``listing_observations`` row: the market values this capture saw
      and the old -> new values it replaced (newest-wins history; nothing is lost, I6).

    Returns ``{"linked_unit": <unit id or None>, "se_listing_id": ...}``."""
    now = captured_at or utcnow_iso()
    row = conn.execute("SELECT id, url, address, neighborhood, attributes, unit_id, se_listing_id "
                       "FROM listings WHERE id = ?", (listing_id,)).fetchone()
    if row is None:
        return {"linked_unit": None, "se_listing_id": None}
    attrs = _load_attrs(row["attributes"]) or {}
    se_id = row["se_listing_id"] or normalize.se_listing_id(url, attrs) \
        or normalize.se_listing_id(row["url"], attrs)
    conn.execute("UPDATE listings SET last_seen_at = ?, first_seen_at = COALESCE(first_seen_at, ?), "
                 "se_listing_id = COALESCE(se_listing_id, ?) WHERE id = ?",
                 (now, now, se_id, listing_id))
    linked = None
    if row["unit_id"] is None:
        _, uid = ensure_building_unit(conn, row["url"], row["address"],
                                      neighborhood=row["neighborhood"], lat=attrs.get("lat"),
                                      lng=attrs.get("lng"), listing_id=int(listing_id), se_id=se_id)
        if uid is not None:
            conn.execute("UPDATE listings SET unit_id = ? WHERE id = ?", (uid, listing_id))
            linked = uid
    fields = {k: v for k, v in (observed or {}).items() if v is not None}
    if changes:
        fields["changes"] = list(changes)
    rent = fields.get("rent")
    conn.execute("INSERT INTO listing_observations (listing_id, captured_at, page_kind, rent, "
                 "fields_json, created_at) VALUES (?,?,?,?,?,?)",
                 (listing_id, now, page_kind or "", rent if _known_value("rent", rent) else None,
                  json.dumps(fields, ensure_ascii=False, default=str), now))
    return {"linked_unit": linked, "se_listing_id": se_id}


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


# G16 newest-wins: the fields the MARKET changes. On a live capture the newest known value
# replaces the stored one and the old value is kept in the capture's observation row; every
# other field stays fill-only.
MARKET_COLUMNS = ("rent", "is_no_fee", "tenant_broker_fee", "security_deposit", "application_fee")
MARKET_ATTRS = ("net_effective_rent", "months_free", "application_fee", "days_on_market",
                "on_market_at", "other_move_in_fees")
# G16: physical facts. A newer value that disagrees with a known one is NOT written: it is
# recorded under attributes['conflicts'] and shown (it may be a parse slip or another unit).
PHYSICAL_COLUMNS = ("bedrooms", "sqft", "floor", "is_rent_stabilized")
PHYSICAL_ATTRS = ("baths", "year_built")
_BOOL_COLUMNS = ("is_no_fee", "is_rent_stabilized")
CONFLICTS_CAP = 20


def _column_value(col, val):
    """A parsed value as the listings column stores it (tri-state booleans as 0/1)."""
    if col in _BOOL_COLUMNS:
        return None if val is None else (1 if val else 0)
    return val


def _known_value(col, val):
    if val is None:
        return False
    if col == "rent":
        return isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0
    if isinstance(val, str):
        return val.strip() not in ("", "unknown")
    return True


def _differs(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) \
            and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(float(a) - float(b)) > 1e-6
    return a != b


def _shown(col, val):
    """A stored value as a person reads it (0/1 back to False/True for the booleans)."""
    if col in _BOOL_COLUMNS and val is not None:
        return bool(val)
    return val


def record_conflicts(attrs, conflicts):
    """Append physical-fact conflicts to ``attrs['conflicts']`` (deduplicated by field and
    seen value, newest kept, capped) — the stored value is never changed (I2)."""
    if not conflicts:
        return False
    have = [c for c in (attrs.get("conflicts") or []) if isinstance(c, dict)]
    seen_keys = {(c.get("field"), json.dumps(c.get("seen"), sort_keys=True)) for c in have}
    added = False
    for c in conflicts:
        k = (c.get("field"), json.dumps(c.get("seen"), sort_keys=True))
        if k not in seen_keys:
            have.append(c)
            seen_keys.add(k)
            added = True
    attrs["conflicts"] = have[-CONFLICTS_CAP:]
    return added


def _apply_fills(conn, row, parsed, newest_wins=False, seen_at=None):
    """Fold a parsed detail dict into a listing row + the grounded extras/description/
    amenities into notes + attributes. Returns ``(changed, changes, conflicts)``:
    the columns actually written (for honest reporting), the market values a newer
    capture replaced (``[{field, old, new}]``), and the physical-fact disagreements
    recorded instead of written.

    Without ``newest_wins`` (the archive backfill, which replays OLD pages) it is the
    G9 behaviour: fill only what is empty, never clobber. With it (a live capture) the
    market fields take the newest known value (G16); a detail page is the strongest
    source, so its rent also marks ``attributes['rent_source'] = 'detail'``.

    G18: a field set by hand (``human_locked``) is never written — a page value that
    disagrees is kept as a suggestion (I7); a value held by a WEAKER source (the listing
    text, the map estimate) is replaced by the page's own field, whose provenance then
    holds it (``take_over``, the old entry kept flat under ``supersedes``)."""
    sets, changed, changes, conflicts = {}, [], [], []
    keys = row.keys()
    when = seen_at or utcnow_iso()
    # attributes bag (read first: the human lock and the provenance live in it)
    try:
        attrs = json.loads(row["attributes"] or "{}")
    except (TypeError, ValueError):
        attrs = {}
    before = json.dumps(attrs, sort_keys=True)

    def locked(col, new):
        """I7: a hand-set field is skipped; a known page value that differs is a suggestion."""
        if not human_locked(attrs, col):
            return False
        cur = _shown(col, row[col]) if col in keys else attrs.get(col)
        seen = _shown(col, _column_value(col, new)) if col in keys else new
        if _known_value(col, seen) and not same_value(cur, seen):
            record_suggestion(attrs, col, cur, seen, "detail page", when)
        return True

    for col in _FILL_IF_EMPTY:
        val = parsed.get(col)
        cur = row[col] if col in keys else None
        if val in (None, "", 0, 0.0) or locked(col, val):
            continue
        if cur in (None, "", 0, 0.0):
            sets[col] = val
    for col in _FILL_IF_NULL:
        new = parsed.get(col)
        if new is None or locked(col, new):
            continue
        newv = _column_value(col, new)
        if row[col] is None:
            sets[col] = newv
        elif weak_held(attrs, col, _shown(col, row[col])):
            # G18 ladder: the page's own field outranks the description / the map estimate.
            if _differs(row[col], newv):
                sets[col] = newv
                if newest_wins and col in MARKET_COLUMNS:
                    changes.append({"field": col, "old": _shown(col, row[col]),
                                    "new": _shown(col, newv)})
            take_over(attrs, col, _shown(col, newv), STRUCTURED_SOURCE, when)
    if newest_wins:
        for col in MARKET_COLUMNS:
            new = _column_value(col, parsed.get(col))
            cur = row[col] if col in keys else None
            if col in sets or not _known_value(col, new) or not _known_value(col, cur) \
                    or human_locked(attrs, col):
                continue
            if _differs(cur, new):
                sets[col] = new
                changes.append({"field": col, "old": _shown(col, cur), "new": _shown(col, new)})
    for col in PHYSICAL_COLUMNS:
        new = _column_value(col, parsed.get(col))
        cur = row[col] if col in keys else None
        if col not in sets and not human_locked(attrs, col) and _known_value(col, new) and \
                _known_value(col, cur) and not (col == "bedrooms" and not cur) and _differs(cur, new):
            conflicts.append({"field": col, "kept": _shown(col, cur), "seen": _shown(col, new),
                              "seen_at": when, "page_kind": "detail"})
    # description -> notes (fill when empty); the #1 brain fuel
    if not (row["notes"] or "").strip() and parsed.get("description"):
        sets["notes"] = parsed["description"]

    # attributes bag: lat/lng/amenities + grounded extras (fill-if-absent)
    if parsed.get("lat") is not None and attrs.get("lat") is None:
        attrs["lat"], attrs["lng"] = parsed["lat"], parsed.get("lng")
    if parsed.get("amenities") and not attrs.get("amenities"):
        attrs["amenities"] = parsed["amenities"]
    if parsed.get("baths") is not None and attrs.get("baths") is None:
        attrs["baths"] = parsed["baths"]
    for k in _ATTR_KEYS:
        new = parsed.get(k)
        if new is None or (k in _ne.ATTRIBUTE_TARGETS and locked(k, new)):
            continue
        if attrs.get(k) is None:
            attrs[k] = new
        elif k in _ne.ATTRIBUTE_TARGETS and weak_held(attrs, k, attrs.get(k)):
            attrs[k] = new                        # G18 ladder (other move-in fees)
            take_over(attrs, k, new, STRUCTURED_SOURCE, when)
    if newest_wins:
        for k in MARKET_ATTRS:
            new, cur = parsed.get(k), attrs.get(k)
            if new is not None and cur is not None and _differs(cur, new) and \
                    not (k in _ne.ATTRIBUTE_TARGETS and human_locked(attrs, k)):
                attrs[k] = new
                changes.append({"field": k, "old": cur, "new": new})
        if _known_value("rent", parsed.get("rent")):
            attrs["rent_source"] = "detail"
    for k in PHYSICAL_ATTRS:
        new, cur = parsed.get(k), attrs.get(k)
        if new is not None and cur is not None and _differs(cur, new):
            conflicts.append({"field": k, "kept": cur, "seen": new, "seen_at": when,
                              "page_kind": "detail"})
    record_conflicts(attrs, conflicts)
    if json.dumps(attrs, sort_keys=True) != before:
        sets["attributes"] = json.dumps(attrs, ensure_ascii=False)

    if sets:
        cols = ", ".join(f"{k} = ?" for k in sets)
        conn.execute(f"UPDATE listings SET {cols} WHERE id = ?",
                     list(sets.values()) + [row["id"]])
        changed = [k for k in sets if k != "attributes"]
        if "attributes" in sets:
            changed.append("attributes")
    return changed, changes, conflicts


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


def ingest_detail(conn, url, html, listing_id=None, parsed=None, live=False):
    """Parse ONE captured StreetEasy detail page and fold its grounded fields into
    the live store: match/create the listing, link its (building, unit), fill NULLs
    (never clobber), seed property-history / transit / media rows, and write an
    immutable snapshot. The shared per-page path behind both the archive backfill and
    the live capture route (§3). Returns a per-page result dict.

    Honesty (I2): only grounded values are written; a page it cannot read is stored
    as a ``raw_only`` snapshot rather than dropped. Idempotent (fill-if-null +
    content_hash dedup + UNIQUE block rows).

    G16: a row is matched by URL, then by StreetEasy listing ID (the same ad under
    another URL shape). ``parsed`` lets the caller pass a ``se_detail.parse_detail``
    result it already has. ``live`` marks a capture a person just made: market fields
    then take the newest value and the capture is recorded (seen times + an
    observation row); the archive backfill replays OLD pages, so it stays fill-only."""
    from .sources import se_detail

    if parsed is None:
        parsed = se_detail.parse_detail(html or "", url or "")
    clean = (url or "").split("?")[0]
    key_url = parsed.get("url") or clean
    se_id = normalize.se_listing_id(key_url, {"listing_id": parsed.get("listing_id")})

    if listing_id is not None:
        row = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
    else:
        row = conn.execute("SELECT * FROM listings WHERE url = ? ORDER BY id LIMIT 1",
                           (key_url,)).fetchone()
        if row is None and se_id:
            # G16: the same StreetEasy listing ID under another URL shape is the same ad.
            row = conn.execute("SELECT * FROM listings WHERE se_listing_id = ? ORDER BY id LIMIT 1",
                               (se_id,)).fetchone()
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

    if row["unit_id"] is None:
        building_id, unit_id = ensure_building_unit(
            conn, key_url, parsed.get("address"), neighborhood=parsed.get("neighborhood"),
            lat=parsed.get("lat"), lng=parsed.get("lng"), listing_id=lid,
            se_id=row["se_listing_id"] or se_id)
        if unit_id is not None:
            conn.execute("UPDATE listings SET unit_id = ? WHERE id = ?", (unit_id, lid))
    else:
        # G16: a linked row keeps its unit; the building that unit belongs to only gains
        # empty fields (and the slug of this URL as an alias). Nothing new is minted.
        unit_id = row["unit_id"]
        bref = conn.execute("SELECT building_id FROM units WHERE id = ?", (unit_id,)).fetchone()
        building_id = int(bref["building_id"]) if bref else None
        if building_id is not None:
            fill_building(conn, building_id, key_url, neighborhood=parsed.get("neighborhood"),
                          lat=parsed.get("lat"), lng=parsed.get("lng"))
    if se_id and not row["se_listing_id"]:
        conn.execute("UPDATE listings SET se_listing_id = ? WHERE id = ?", (se_id, lid))

    changed, changes, conflicts = _apply_fills(conn, row, parsed, newest_wins=live)
    added = _seed_blocks(conn, lid, building_id, unit_id, parsed.get("_blocks") or {})
    # G15.3: now that the amenities / fee are filled and the building's transit rows
    # exist, derive the scorer's signals for THIS listing (fill-only, with provenance).
    # Reported apart from ``changed`` (those are parsed fields; these are derived ones).
    derived = apply_derived_signals(conn, lid)

    payload = {k: v for k, v in parsed.items() if not k.startswith("_")}
    payload["_blocks"] = parsed.get("_blocks")
    snap = write_snapshot(conn, lid, key_url, payload,
                          parse_status=parsed.get("_parse_status") or "parsed",
                          stamp_seen=live or created)
    if live:
        observed = {k: parsed.get(k) for k in MARKET_COLUMNS + MARKET_ATTRS
                    if parsed.get(k) is not None}
        # The observation's rent is the rent the listing HOLDS after this capture (what a
        # person is shown as "now"); a seen value that was not applied is kept beside it.
        held = conn.execute("SELECT rent FROM listings WHERE id = ?", (lid,)).fetchone()["rent"]
        if observed.get("rent") is not None and _differs(observed["rent"], held):
            observed["seen_rent"] = observed["rent"]
        observed["rent"] = held
        record_capture(conn, lid, key_url, "detail", observed=observed, changes=changes)
    # G18 (§3.1/§3.2): read THIS capture's own description (rules, $0) after its snapshot,
    # and estimate the subway walk from the map when StreetEasy gave no station. A replay
    # (the archive backfill) never overrides a text a live capture read. Each of its steps
    # writes in ONE statement, so a failure leaves nothing half-written and never costs the
    # capture itself (logged; the next pass retries).
    try:
        evidence = apply_listing_evidence(conn, lid, text=parsed.get("description"), live=live,
                                          derive=False, snapshot_id=snap["snapshot_id"], log=live)
    except Exception:
        import logging
        logging.getLogger("nest").exception("G18 evidence pass failed for listing %s", lid)
        evidence = None

    return {"listing_id": lid, "created": created, "changed": changed,
            "derived": derived, "changes": changes, "conflicts": conflicts,
            "raw_only": parsed.get("_parse_status") == "raw_only",
            "snapshot": snap["action"], "blocks": added, "note_evidence": evidence}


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
             "signals_derived": {}, "note_evidence": {}}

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
        for k in ((res.get("note_evidence") or {}).get("changes") or {}):
            tally["note_evidence"][k] = tally["note_evidence"].get(k, 0) + 1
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
    cell is unreadable is skipped rather than rewritten.

    G18 (``derive_fills`` itself is unchanged): a target set by hand is dropped from the
    fills BEFORE the update — a derivation that disagrees with it is recorded as a
    suggestion (I7) — and a value held by a WEAKER source (the listing text, the MTA map
    estimate) is offered to ``derive_fills`` as unknown, so an amenity slug or StreetEasy's
    own station row replaces it, the old entry kept flat under ``supersedes``."""
    row = conn.execute(
        "SELECT id, unit_id, walkup_or_elevator, laundry, nearest_subway, subway_lines, "
        "application_fee, attributes FROM listings WHERE id = ?", (listing_id,),
    ).fetchone()
    if row is None:
        return []
    attrs = _load_attrs(row["attributes"])
    if attrs is None:
        return []
    # What derive_fills sees: a hand-set target as unknown (so it says what it WOULD fill, for
    # the suggestion) and a weak source's value as unknown (so the stronger source replaces it).
    cols, view, weak = dict(row), dict(attrs), set()
    for t in ("walkup_or_elevator", "laundry", "nearest_subway", "subway_lines", "application_fee",
              "dishwasher", "subway_walk_min"):
        stored = attrs.get(t) if t in ("dishwasher", "subway_walk_min") else _shown(t, row[t])
        lock = human_locked(attrs, t)
        if not lock and not _derivation_may_replace(attrs, t, stored):
            continue
        if not lock:
            weak.add(t)
        if t in ("dishwasher", "subway_walk_min"):
            view.pop(t, None)
        else:
            cols[t] = _UNKNOWN_COLUMN.get(t)
    col_sets, attr_sets, prov = derive_fills(cols, view, nearest_station(conn, row["unit_id"]))
    new_attrs = dict(attrs)
    suggested = False
    for t in list(prov):
        if human_locked(attrs, t):
            seen = col_sets.pop(t) if t in col_sets else attr_sets.pop(t, None)
            entry = prov.pop(t)
            cur = attrs.get(t) if t in ("dishwasher", "subway_walk_min") else _shown(t, row[t])
            if not same_value(cur, seen):
                suggested = record_suggestion(new_attrs, t, cur, seen, entry.get("from"),
                                              utcnow_iso()) or suggested
        elif t in weak:
            prov[t] = {**prov[t], "supersedes": _flat(provenance(attrs, t))}
    if not prov and not suggested:
        return []
    new_attrs.update(attr_sets)
    if prov:
        derived = dict(attrs["derived"]) if isinstance(attrs.get("derived"), dict) else {}
        derived.update(prov)                 # a re-derived target replaces its stale entry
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


# --------------------------------------------------------------------------- #
#  G16 — unit identity: one key per apartment, every listing kept              #
# --------------------------------------------------------------------------- #
# The Human approved (2026-10-01) the G16 data-model review: an apartment is keyed by
# identity address + unit number + locality; a listing stays one row per advertisement
# under its unit; only a shared StreetEasy listing ID merges two rows on its own.
G16_MARKER = "g16_unit_identity"
G16_RETIRE_REASON = ("Data hygiene (G16): not a listing - a StreetEasy search page that the "
                     "pre-G15.3 parser stored as a $0 place. Retired by status; the row is kept (I6).")


def not_a_listing(url, rent):
    """True for a row that is a StreetEasy SEARCH page (or the bare site root) stored as a
    place with no rent: the pre-G15.3 fake-place bug. A row with a known rent is never
    judged here (a person or a parser saw a price), nor is a manual row with no URL."""
    from urllib.parse import urlsplit

    from .sources.se_parser import is_search_url
    from .sources.se_url import is_streeteasy_url

    if _known_value("rent", rent):
        return False
    u = (url or "").strip()
    if not u or not is_streeteasy_url(u):
        return False
    if is_search_url(u):
        return True
    return urlsplit(u).path.strip("/") == ""


def retire_non_listings(conn):
    """Retire every not-a-listing row the Human's G15.3 way: status 'rejected', a
    'reject' feedback event carrying the reason, a decision_log entry — and NO
    ``apply_feedback``, so no preference weight moves. Nothing is deleted (I6)."""
    now = utcnow_iso()
    retired = []
    for r in conn.execute("SELECT id, url, rent, status FROM listings ORDER BY id").fetchall():
        if r["status"] == "rejected" or not not_a_listing(r["url"], r["rent"]):
            continue
        conn.execute("UPDATE listings SET status = 'rejected' WHERE id = ?", (r["id"],))
        conn.execute("INSERT INTO feedback_events (listing_id, kind, reason, created_at) "
                     "VALUES (?,?,?,?)", (r["id"], "reject", G16_RETIRE_REASON, now))
        _log(conn, "hygiene", f"Retired listing {r['id']}: not a listing (G16 data hygiene).",
             payload={"url": r["url"], "rule": "search page or site root stored with no rent",
                      "preference_weights": "unchanged (apply_feedback not run)"},
             listing_id=int(r["id"]))
        retired.append(int(r["id"]))
    return retired


def _building_locality(conn, b):
    """A building's locality from its own slug, else from the listings filed under it
    (one agreed value). Conflicting or absent evidence gives '' — never a guess."""
    slug = b["slug"] or ""
    if slug and not slug.startswith("rental-"):
        found = normalize.locality("/building/" + slug)
        if found:
            return found
    seen = set()
    for r in conn.execute("SELECT l.url, l.neighborhood FROM listings l JOIN units u ON u.id = l.unit_id "
                          "WHERE u.building_id = ?", (b["id"],)):
        found = normalize.locality(r["url"], r["neighborhood"])
        if found:
            seen.add(found)
    if not seen and b["neighborhood"]:
        found = normalize.locality(None, b["neighborhood"])
        if found:
            seen.add(found)
    return seen.pop() if len(seen) == 1 else ""


def merge_building(conn, loser, survivor):
    """Fold building ``loser`` into ``survivor``: its units move over (a unit number the
    survivor already has is merged into that unit: listings re-pointed, history copied),
    its transit rows are copied, empty survivor fields are filled, its slug becomes an
    alias of the survivor, and the loser row is KEPT with ``merged_into`` set (I6).
    Returns ``{units_moved, units_merged, history_copied}``."""
    now = utcnow_iso()
    out = {"units_moved": 0, "units_merged": 0, "history_copied": 0}
    for u in conn.execute("SELECT id, unit_number FROM units WHERE building_id = ? "
                          "AND merged_into IS NULL ORDER BY id", (loser,)).fetchall():
        twin = conn.execute("SELECT id FROM units WHERE building_id = ? AND unit_number = ?",
                            (survivor, u["unit_number"])).fetchone()
        if twin is None:
            conn.execute("UPDATE units SET building_id = ? WHERE id = ?", (survivor, u["id"]))
            out["units_moved"] += 1
            continue
        tid = int(twin["id"])
        conn.execute("UPDATE listings SET unit_id = ? WHERE unit_id = ?", (tid, u["id"]))
        for ev in [dict(r) for r in conn.execute(
                "SELECT event_date, event_type, price, source_listing_ref FROM property_history "
                "WHERE unit_id = ? ORDER BY id", (u["id"],))]:
            out["history_copied"] += _copy_history_row(conn, tid, ev)
        conn.execute("UPDATE units SET merged_into = ? WHERE id = ?", (tid, u["id"]))
        out["units_merged"] += 1
    conn.execute("INSERT OR IGNORE INTO transit_proximity (building_id, lines, station, distance_text, "
                 "distance_feet, created_at) SELECT ?, lines, station, distance_text, distance_feet, ? "
                 "FROM transit_proximity WHERE building_id = ?", (survivor, now, loser))
    lb = conn.execute("SELECT * FROM buildings WHERE id = ?", (loser,)).fetchone()
    sb = conn.execute("SELECT * FROM buildings WHERE id = ?", (survivor,)).fetchone()
    fills = {}
    for col in ("name", "neighborhood", "borough"):
        if not (sb[col] or "") and (lb[col] or ""):
            fills[col] = lb[col]
    for col in ("lat", "lng", "year_built", "stories", "unit_count"):
        if sb[col] is None and lb[col] is not None:
            fills[col] = lb[col]
    if fills:
        sets = ", ".join(f"{k} = ?" for k in fills) + ", updated_at = ?"
        conn.execute(f"UPDATE buildings SET {sets} WHERE id = ?", list(fills.values()) + [now, survivor])
    conn.execute("UPDATE building_aliases SET building_id = ? WHERE building_id = ?", (survivor, loser))
    if lb["slug"]:
        conn.execute("INSERT OR IGNORE INTO building_aliases (slug, building_id, created_at) "
                     "VALUES (?,?,?)", (lb["slug"], survivor, now))
    conn.execute("UPDATE buildings SET merged_into = ?, updated_at = ? WHERE id = ?",
                 (survivor, now, loser))
    return out


def rekey_buildings(conn):
    """Give every live building its natural key and merge the buildings that share one
    (the oldest row survives). A building of unknown locality joins a keyed building only
    when the identity address matches AND both have coordinates within 30 m. Every slug is
    recorded as an alias. Returns the counts plus each merge ``{loser, survivor, key}``."""
    now = utcnow_iso()
    rows = conn.execute("SELECT * FROM buildings WHERE merged_into IS NULL ORDER BY id").fetchall()
    info = {}
    for b in rows:
        ident = normalize.identity_address(b["address"]) or ""
        held = b["address_key"] or ""
        if held:
            # Keyed already (by ensure_building_unit, with its evidence): kept as is, so a
            # recomputed key can never collide with a live building that holds it.
            loc = b["locality"] or held.rsplit("|", 1)[-1]
            key = held
        else:
            loc = _building_locality(conn, b)
            key = f"{ident}|{loc}" if ident and loc else ""
        info[int(b["id"])] = {"ident": ident, "loc": loc, "key": key,
                              "lat": b["lat"], "lng": b["lng"], "slug": b["slug"]}
    for bid, i in info.items():
        if i["slug"]:
            conn.execute("INSERT OR IGNORE INTO building_aliases (slug, building_id, created_at) "
                         "VALUES (?,?,?)", (i["slug"], bid, now))
    groups: dict = {}
    for bid, i in info.items():
        if i["key"]:
            groups.setdefault(i["key"], []).append(bid)
    merges, totals = [], {"units_moved": 0, "units_merged": 0, "history_copied": 0}

    def _fold(loser, survivor, key):
        res = merge_building(conn, loser, survivor)
        for k in totals:
            totals[k] += res[k]
        merges.append({"loser": loser, "survivor": survivor, "key": key})

    for key, ids in groups.items():
        survivor = min(ids)
        for loser in sorted(ids):
            if loser != survivor:
                _fold(loser, survivor, key)
        conn.execute("UPDATE buildings SET address_key = ?, locality = ? WHERE id = ?",
                     (key, info[survivor]["loc"], survivor))
    joined_by_geo = 0
    for bid, i in info.items():
        if i["key"] or not i["ident"] or i["lat"] is None or i["lng"] is None:
            continue
        for key, ids in groups.items():
            survivor = min(ids)
            s = info[survivor]
            if s["ident"] == i["ident"] and s["lat"] is not None and s["lng"] is not None and \
                    _metres(i["lat"], i["lng"], s["lat"], s["lng"]) <= GEO_SAME_BUILDING_M:
                _fold(bid, survivor, key)
                joined_by_geo += 1
                break
    unkeyed = sum(1 for i in info.values() if not i["key"]) - joined_by_geo
    return {"buildings": len(rows), "keyed": len(groups), "unkeyed": unkeyed,
            "merged": len(merges), "joined_by_coordinates": joined_by_geo,
            "merges": merges, **totals}


def split_blank_units(conn):
    """Move every listing off a shared '' (unknown-unit) unit onto its own provisional
    unit (``~<StreetEasy listing id>`` or ``~L<listing id>``). Price history on the blank
    unit is COPIED to the unit of the listing whose own snapshots seeded it (all of it when
    one listing was there); a row no listing can be shown to own stays where it is and is
    counted. The blank unit rows are kept (I6). Returns the counts."""
    now = utcnow_iso()
    moved, copied, unattributed, units_split = [], 0, 0, 0
    for u in conn.execute("SELECT id, building_id FROM units WHERE unit_number = '' "
                          "AND merged_into IS NULL ORDER BY id").fetchall():
        members = conn.execute("SELECT id, se_listing_id FROM listings WHERE unit_id = ? ORDER BY id",
                               (u["id"],)).fetchall()
        if not members:
            continue
        units_split += 1
        target = {}
        for m in members:
            un = PROVISIONAL_PREFIX + (m["se_listing_id"] or f"L{int(m['id'])}")
            conn.execute("INSERT OR IGNORE INTO units (building_id, unit_number, provisional, created_at) "
                         "VALUES (?,?,1,?)", (u["building_id"], un, now))
            pid = int(conn.execute("SELECT id FROM units WHERE building_id = ? AND unit_number = ?",
                                   (u["building_id"], un)).fetchone()["id"])
            conn.execute("UPDATE listings SET unit_id = ? WHERE id = ?", (pid, m["id"]))
            target[int(m["id"])] = pid
            moved.append({"listing_id": int(m["id"]), "from_unit": int(u["id"]), "to_unit": pid})
        history = [dict(r) for r in conn.execute(
            "SELECT event_date, event_type, price, source_listing_ref FROM property_history "
            "WHERE unit_id = ? ORDER BY id", (u["id"],))]
        if not history:
            continue
        if len(target) == 1:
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
    return {"units_split": units_split, "listings_moved": len(moved), "moved": moved,
            "history_copied": copied, "history_unattributed": unattributed}


def link_unlinked(conn):
    """Link every listing that has no unit yet (search-page captures before G16), except
    the retired not-a-listing rows (a search page must never be filed as a place)."""
    linked = []
    for r in conn.execute("SELECT id, url, address, neighborhood, attributes, rent, se_listing_id "
                          "FROM listings WHERE unit_id IS NULL ORDER BY id").fetchall():
        if not_a_listing(r["url"], r["rent"]):
            continue
        attrs = _load_attrs(r["attributes"]) or {}
        _, uid = ensure_building_unit(conn, r["url"], r["address"], neighborhood=r["neighborhood"],
                                      lat=attrs.get("lat"), lng=attrs.get("lng"),
                                      listing_id=int(r["id"]), se_id=r["se_listing_id"])
        if uid is not None:
            conn.execute("UPDATE listings SET unit_id = ? WHERE id = ?", (uid, r["id"]))
            linked.append(int(r["id"]))
    return linked


def join_same_listing_id(conn):
    """Rows that share a StreetEasy listing ID are ONE advertisement (the Human's only
    automatic merge). Their display fold is the dedup ladder's job; here a row parked on a
    provisional unit (or none) joins the real unit its twin sits on, when exactly one real
    unit is involved. Returns ``{groups, rows_in_groups, relinked}``."""
    groups = conn.execute(
        "SELECT se_listing_id, GROUP_CONCAT(id) ids FROM listings WHERE se_listing_id IS NOT NULL "
        "AND status <> 'rejected' GROUP BY se_listing_id HAVING COUNT(*) > 1").fetchall()
    relinked, rows = [], 0
    for g in groups:
        ids = sorted(int(x) for x in g["ids"].split(","))
        rows += len(ids)
        units = {}
        for lid in ids:
            r = conn.execute("SELECT l.unit_id, u.provisional FROM listings l LEFT JOIN units u "
                             "ON u.id = l.unit_id WHERE l.id = ?", (lid,)).fetchone()
            units[lid] = (r["unit_id"], r["provisional"])
        real = {uid for uid, prov in units.values() if uid is not None and not prov}
        if len(real) != 1:
            continue
        dest = next(iter(real))
        for lid, (uid, prov) in units.items():
            if uid != dest and (uid is None or prov):
                conn.execute("UPDATE listings SET unit_id = ? WHERE id = ?", (dest, lid))
                relinked.append({"listing_id": lid, "to_unit": dest,
                                 "se_listing_id": g["se_listing_id"]})
    return {"groups": len(groups), "rows_in_groups": rows, "relinked": relinked}


def backfill_observations(conn):
    """One 'backfill' observation per listing that has none: the market state at the start
    of G16 recording, dated by when the listing was first seen. Labelled as a backfill so it
    is never mistaken for a capture."""
    n = 0
    for r in conn.execute(
            "SELECT id, url, rent, is_no_fee, tenant_broker_fee, security_deposit, application_fee, "
            "first_seen_at, created_at FROM listings l WHERE NOT EXISTS (SELECT 1 FROM "
            "listing_observations o WHERE o.listing_id = l.id) ORDER BY id").fetchall():
        if not_a_listing(r["url"], r["rent"]):
            continue
        fields = {"rent": r["rent"] if _known_value("rent", r["rent"]) else None,
                  "is_no_fee": _shown("is_no_fee", r["is_no_fee"]),
                  "tenant_broker_fee": r["tenant_broker_fee"],
                  "security_deposit": r["security_deposit"], "application_fee": r["application_fee"]}
        fields = {k: v for k, v in fields.items() if v is not None}
        fields["note"] = "state when G16 began recording observations"
        when = r["first_seen_at"] or r["created_at"]
        conn.execute("INSERT INTO listing_observations (listing_id, captured_at, page_kind, rent, "
                     "fields_json, created_at) VALUES (?,?,?,?,?,?)",
                     (r["id"], when, "backfill", fields.get("rent"),
                      json.dumps(fields, ensure_ascii=False), utcnow_iso()))
        n += 1
    return n


def run_g16_migration(conn, force=False, backup=None, dry_run=False):
    """G16 — the ONE-TIME startup pass, gated by a settings marker (the G15.3 pattern).
    In ONE transaction: (1) seed missing seen times from ``created_at``; (2) fill StreetEasy
    listing IDs; (3) retire the not-a-listing rows; (4) move listings off shared '' units
    onto their own provisional units; (5) key every building by identity address + locality
    and merge the buildings that share a key; (6) link every unlinked listing;
    (7) join rows that share a listing ID onto one real unit; (8) one backfill observation
    per listing. A failure rolls back and leaves the marker unset (retried next start).

    ``dry_run`` runs every step and then ROLLS BACK: the returned report is what the real
    run would do, and nothing is written. Returns ``{"gated": True}`` once applied."""
    marker = conn.execute("SELECT value FROM settings WHERE key = ?", (G16_MARKER,)).fetchone()
    if marker is not None and not force and not dry_run:
        return {"gated": True, "changed": 0}
    try:
        seen = conn.execute(
            "UPDATE listings SET first_seen_at = COALESCE(first_seen_at, created_at), "
            "last_seen_at = COALESCE(last_seen_at, created_at) "
            "WHERE first_seen_at IS NULL OR last_seen_at IS NULL").rowcount
        ids = 0
        for r in conn.execute("SELECT id, url, attributes FROM listings WHERE se_listing_id IS NULL "
                              "ORDER BY id").fetchall():
            sid = normalize.se_listing_id(r["url"], _load_attrs(r["attributes"]) or {})
            if sid:
                conn.execute("UPDATE listings SET se_listing_id = ? WHERE id = ?", (sid, r["id"]))
                ids += 1
        retired = retire_non_listings(conn)
        blanks = split_blank_units(conn)
        buildings = rekey_buildings(conn)
        linked = link_unlinked(conn)
        same_ad = join_same_listing_id(conn)
        observations = backfill_observations(conn)
        report = {
            "gated": False, "dry_run": bool(dry_run),
            "seen_times_seeded": seen, "listing_ids_filled": ids,
            "retired": retired,
            "buildings": {k: v for k, v in buildings.items() if k != "merges"},
            "building_merges": buildings["merges"],
            "blank_units": {k: v for k, v in blanks.items() if k != "moved"},
            "linked": len(linked),
            "same_listing_id": {k: v for k, v in same_ad.items() if k != "relinked"},
            "same_listing_id_relinked": same_ad["relinked"],
            "observations_backfilled": observations,
        }
        report["changed"] = (seen + ids + len(retired) + buildings["merged"] + buildings["keyed"]
                             + blanks["listings_moved"] + len(linked) + len(same_ad["relinked"])
                             + observations)
        if dry_run:
            conn.rollback()
            return report
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                     (G16_MARKER, json.dumps(utcnow_iso())))
        _log(conn, "migration",
             f"G16 unit identity: {buildings['keyed']} buildings keyed by address + locality, "
             f"{buildings['merged']} split buildings merged; {blanks['listings_moved']} listings moved "
             f"off shared blank units; {len(linked)} unlinked listings linked; "
             f"{len(retired)} not-a-listing rows retired by status; {seen} seen times seeded; "
             f"{ids} StreetEasy listing IDs filled; {observations} backfill observations. "
             "Nothing deleted (I6)."
             + (f" Safety backup first: {backup['path']} ({backup['bytes']:,} bytes)."
                if backup else ""),
             payload={**report, "backup": dict(backup) if backup else None, "forced": bool(force),
                      "blank_unit_moves": blanks["moved"], "linked_ids": linked})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return report


# --------------------------------------------------------------------------- #
#  G18 — read the listing: grounded evidence from the description text         #
# --------------------------------------------------------------------------- #
# The Human's decisions D1–D24 (evolution/G18-note-evidence.md). The pure reading lives in
# ``enrichment.note_evidence`` (rules, LLM gates, reconciler) and ``enrichment.mta`` (the
# subway walk from map coordinates); this section WRITES their results (§3.6):
#
#   * the source-strength ladder — human > structured page field / amenity slug / StreetEasy
#     transit row > MTA estimate > listing text > nothing; a weaker value never locks out a
#     stronger one (``weak_held`` / ``take_over``, honoured by every writer above);
#   * the currency rule — a provenance entry governs its field only while
#     ``entry.value == the stored value`` (the test ``_estimate_basis`` uses); G18 never
#     refreshes or retracts a value someone else changed since (a compare-and-swap);
#   * the human lock — ONE predicate, ``human_locked``; a source that disagrees with a
#     hand-set value is recorded as a suggestion, never written (I7);
#   * conflicts are visible (``attributes.note_evidence.conflicts`` + a zero-weight scorer
#     flag) and every change is in decision_log (I6). A run that changes nothing writes
#     nothing. No LLM call is ever made here: the LLM half hands in its result (S6).
G18_MARKER = "g18_note_evidence"           # value: the RULES_VERSION the one-time pass ran with
G18_RESCORE_PENDING = "g18_rescore_pending"
NOTE_LLM_SETTING = "note_evidence_llm"     # per dataset; absent = on
NOTE_EVENT = "note_evidence"               # decision_log event_type of one listing's change
TEXT_SOURCE = "listing_text"
MTA_SOURCE = "mta_stations"
HUMAN_SOURCE = "human"
STRUCTURED_SOURCE = "structured"           # a page field that replaced a weaker value
# G20: the photos sit on the text's rung, so a page field or an amenity slug replaces them too.
WEAK_SOURCES = frozenset({TEXT_SOURCE, MTA_SOURCE, _pe.SOURCE})
DERIVED_SOURCES = frozenset({"amenities", "transit_proximity", "attributes.application_fee"})
SUGGESTIONS_KEY = "lock_suggestions"       # attributes key: what disagreeing sources said
SUPERSEDED_CAP = 20
# The unknown sentinel of each TEXT column a retraction may clear (other columns -> NULL).
_UNKNOWN_COLUMN = {"walkup_or_elevator": "unknown", "laundry": "unknown", "nearest_subway": "",
                   "subway_lines": "", "utilities_included": ""}
_SUBWAY_FIELDS = ("subway_walk_min", "nearest_subway", "subway_lines")
EVIDENCE_FIELDS = _ne.TARGETS + ("nearest_subway", "subway_lines")
# How a kept value's source reads in a conflict ("we kept X (from the amenity list)").
_KEPT_FROM = {"amenities": "from the amenity list", "transit_proximity": "from StreetEasy's station list",
              "attributes.application_fee": "from the fee schedule", STRUCTURED_SOURCE: "from the listing page",
              MTA_SOURCE: "est. from map distance"}
# llm state (attributes.note_evidence.llm.status) -> the reconciler's llm_status.
_LLM_TO_RECONCILE = {"read": "read", "owed": "pending", "not_read": "pending", "failed": "failed",
                     "unavailable": "unavailable", "off": "off"}


# --- the ladder, shared by every writer -------------------------------------------------- #
def same_value(a, b) -> bool:
    """Do two stored / read values say the same thing? 0/1 columns equal booleans, numbers
    compare to a millionth, lists and dicts by content, text by its stripped form."""
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= 1e-6
    if isinstance(a, str) and isinstance(b, str):
        return a.strip() == b.strip()
    if isinstance(a, (list, dict)) or isinstance(b, (list, dict)):
        return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)
    return a == b


def is_unknown(target, val) -> bool:
    """The unknown state of a G18 field (NULL, '', 'unknown')."""
    return val is None or (isinstance(val, str) and val.strip() in ("", "unknown"))


def provenance(attrs, target):
    """The provenance entry ``attributes['derived'][target]``, or None."""
    derived = attrs.get("derived") if isinstance(attrs, dict) else None
    entry = derived.get(target) if isinstance(derived, dict) else None
    return entry if isinstance(entry, dict) else None


def human_locked(attrs, target) -> bool:
    """I7: True when a person set ``target`` by hand (``{from: 'human', value, verdict, prior,
    at}``), an explicit 'unknown' included. EVERY writer honours it — G18, the G15.3
    derivation, detail and search-card merges, the map estimate — and records a source that
    disagrees as a suggestion instead of writing it."""
    entry = provenance(attrs, target)
    return entry is not None and entry.get("from") == HUMAN_SOURCE


def is_current(entry, stored) -> bool:
    """The currency rule: an entry governs its field only while its value is the stored one."""
    return isinstance(entry, dict) and not is_unknown(None, stored) and same_value(entry.get("value"), stored)


def weak_held(attrs, target, stored) -> bool:
    """True when ``target``'s stored value is held, still current, by a WEAK source (the
    listing text, the MTA map estimate or the photos): a stronger source may replace it."""
    entry = provenance(attrs, target)
    return entry is not None and entry.get("from") in WEAK_SOURCES and is_current(entry, stored)


def _flat(entry):
    """``supersedes`` is flat: the one value replaced, never a chain."""
    return {k: v for k, v in entry.items() if k != "supersedes"} if isinstance(entry, dict) else None


def take_over(attrs, target, value, source=STRUCTURED_SOURCE, when=None):
    """A stronger source now holds ``target``: its entry replaces the weak one, which is kept
    flat under ``supersedes`` (decision_log keeps the full history, I6)."""
    old = provenance(attrs, target)
    derived = dict(attrs["derived"]) if isinstance(attrs.get("derived"), dict) else {}
    derived[target] = {"from": source, "value": value, "at": when or utcnow_iso(),
                       "supersedes": _flat(old)}
    attrs["derived"] = derived


def record_suggestion(attrs, target, kept, seen, source, when=None) -> bool:
    """I7: a source that disagrees with a hand-set value is RECORDED under
    ``attributes['lock_suggestions']`` ("a capture on <date> shows X"), never written.
    Deduplicated by (field, seen, source), newest kept, capped. True when one was added."""
    have = [x for x in (attrs.get(SUGGESTIONS_KEY) or []) if isinstance(x, dict)]
    key = (target, json.dumps(seen, sort_keys=True, default=str), source)
    if any((x.get("field"), json.dumps(x.get("seen"), sort_keys=True, default=str), x.get("from")) == key
           for x in have):
        return False
    have.append({"field": target, "kept": kept, "seen": seen, "from": source,
                 "seen_at": when or utcnow_iso()})
    attrs[SUGGESTIONS_KEY] = have[-CONFLICTS_CAP:]
    return True


def _derivation_may_replace(attrs, target, stored) -> bool:
    """May an amenity slug / StreetEasy station row replace ``target``'s value? Only one a
    WEAK source holds — and not a reading that already upgraded a derived value (D5), nor a
    stated in-unit washer over a building's bare 'laundry' slug (more specific, same way)."""
    if not weak_held(attrs, target, stored):
        return False
    sup = provenance(attrs, target).get("supersedes")
    if isinstance(sup, dict) and sup.get("from") in DERIVED_SOURCES:
        return False
    if target == "laundry" and stored == "in_unit":
        amen = amenity_signals(attrs.get("amenities")).get("laundry")
        if amen and amen[0] == "in_building":
            return False
    return True


def _same_entry(a, b) -> bool:
    def strip(e):
        return {k: v for k, v in (e or {}).items() if k != "at"}
    return json.dumps(strip(a), sort_keys=True, default=str) == json.dumps(strip(b), sort_keys=True,
                                                                            default=str)


def _field_value(row, attrs, target):
    """A G18 field as the scorer reads it (0/1 columns back to booleans)."""
    if target in _ne.ATTRIBUTE_TARGETS:
        return attrs.get(target)
    return _shown(target, row[target])


def listing_coords(conn, unit_id, attrs):
    """``(lat, lng)`` of a listing: its own attributes, else its building's (following
    ``merged_into``); None when neither is a real coordinate."""
    from .enrichment import mta

    own = mta._coords((attrs or {}).get("lat"), (attrs or {}).get("lng"))
    if own is not None or unit_id is None:
        return own
    u = conn.execute("SELECT building_id FROM units WHERE id = ?",
                     (resolve_merged(conn, "units", int(unit_id)),)).fetchone()
    if u is None or u["building_id"] is None:
        return None
    b = conn.execute("SELECT lat, lng FROM buildings WHERE id = ?",
                     (resolve_merged(conn, "buildings", int(u["building_id"])),)).fetchone()
    return mta._coords(b["lat"], b["lng"]) if b is not None else None


def _unit_number(conn, unit_id):
    """The listing's G16 unit number (the other-unit gate's reference), or None."""
    if unit_id is None:
        return None
    u = conn.execute("SELECT unit_number FROM units WHERE id = ?",
                     (resolve_merged(conn, "units", int(unit_id)),)).fetchone()
    return u["unit_number"] if u is not None and u["unit_number"] else None


def note_llm_enabled(conn) -> bool:
    """The per-dataset ``note_evidence_llm`` setting (absent = on). Off ignores the LLM half."""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (NOTE_LLM_SETTING,)).fetchone()
    if row is None:
        return True
    try:
        val = json.loads(row["value"])
    except (TypeError, ValueError):
        return True
    if isinstance(val, str):
        return val.strip().lower() not in ("off", "false", "no", "0", "")
    return bool(val)


# --- the subway walk from the map (§3.7) ------------------------------------------------- #
def apply_mta_estimate(conn, listing_id) -> dict:
    """G18 §3.7 (D10): for a listing with coordinates (its own, else its building's) and NO
    StreetEasy transit row, estimate the subway walk from the nearest station of the vendored
    MTA table ($0, offline; nothing beyond a mile, nothing known to be outside the five
    boroughs). Fills ``subway_walk_min`` when blank, refreshes its own still-current estimate,
    and replaces a value only the listing text holds (the ladder); ``nearest_subway`` /
    ``subway_lines`` are filled as a coherent pair when blank. A StreetEasy row replaces the
    estimate later (``apply_derived_signals``); an estimate that no longer applies is
    retracted. Never over a human lock. Returns ``{field: [prior, new]}`` of what changed."""
    from .enrichment import mta

    row = conn.execute("SELECT id, unit_id, url, neighborhood, nearest_subway, subway_lines, "
                       "attributes FROM listings WHERE id = ?", (listing_id,)).fetchone()
    if row is None:
        return {}
    attrs = _load_attrs(row["attributes"])
    if attrs is None or nearest_station(conn, row["unit_id"]) is not None:
        return {}                              # StreetEasy's own station distance governs
    coords = listing_coords(conn, row["unit_id"], attrs)
    est = mta.estimate_for(coords[0], coords[1], row["url"], row["neighborhood"]) if coords else None
    now = utcnow_iso()
    new_attrs = dict(attrs)
    derived = dict(attrs["derived"]) if isinstance(attrs.get("derived"), dict) else {}
    stored = {"subway_walk_min": attrs.get("subway_walk_min"),
              "nearest_subway": (row["nearest_subway"] or "").strip(),
              "subway_lines": (row["subway_lines"] or "").strip()}
    col_sets, changes = {}, {}

    def held_by(t, sources):
        e = derived.get(t)
        return isinstance(e, dict) and e.get("from") in sources and is_current(e, stored[t])

    def put(t, value, entry):
        if t == "subway_walk_min":
            if value is None:
                new_attrs.pop(t, None)
            else:
                new_attrs[t] = value
        else:
            col_sets[t] = value if value is not None else ""
        if entry is None:
            derived.pop(t, None)
        else:
            derived[t] = entry
        if not same_value(stored[t], value) and not (is_unknown(t, stored[t]) and is_unknown(t, value)):
            changes[t] = [stored[t], value]

    def retract(t):
        sup = derived[t].get("supersedes")
        if isinstance(sup, dict) and sup.get("from") != MTA_SOURCE and not is_unknown(t, sup.get("value")):
            put(t, sup["value"], dict(sup))
        else:
            put(t, None, None)

    mine = {t: held_by(t, {MTA_SOURCE}) for t in _SUBWAY_FIELDS}
    locked = {t: human_locked(attrs, t) for t in _SUBWAY_FIELDS}
    for t in _SUBWAY_FIELDS:
        if locked[t] and est is not None and not same_value(stored[t], est[t]):
            record_suggestion(new_attrs, t, stored[t], est[t], MTA_SOURCE, now)
    if est is None:
        for t in _SUBWAY_FIELDS:
            if mine[t] and not locked[t]:
                retract(t)                     # the estimate no longer applies
    else:
        t = "subway_walk_min"
        entry = est["provenance"][t]
        if not locked[t]:
            if is_unknown(t, stored[t]):
                put(t, est[t], {**entry, "supersedes": None})
            elif mine[t]:
                new = {**entry, "supersedes": derived[t].get("supersedes")}
                if not same_value(stored[t], est[t]) or not _same_entry(derived[t], new):
                    put(t, est[t], new)
            elif held_by(t, {TEXT_SOURCE}):
                put(t, est[t], {**entry, "supersedes": _flat(derived[t])})   # map > listing text
        # The station name + its lines are one fact (derive_fills' coherent-pair rule); a value
        # this estimate itself wrote counts as blank so a moved pin refreshes both halves.
        eff = {f: ("" if mine[f] else stored[f]) for f in ("nearest_subway", "subway_lines")}
        name, lines = est["nearest_subway"], est["subway_lines"]
        for f, other, mine_val, other_val in (("nearest_subway", "subway_lines", name, lines),
                                              ("subway_lines", "nearest_subway", lines, name)):
            if locked[f] or not mine_val or eff[f] or (eff[other] and eff[other] != other_val):
                continue
            new = {**est["provenance"][f],
                   "supersedes": derived[f].get("supersedes") if mine[f] else None}
            if not mine[f] or not same_value(stored[f], mine_val) or not _same_entry(derived[f], new):
                put(f, mine_val, new)
    if derived or "derived" in attrs:
        new_attrs["derived"] = derived
    if not col_sets and json.dumps(new_attrs, sort_keys=True) == json.dumps(attrs, sort_keys=True):
        return {}
    sets = dict(col_sets)
    sets["attributes"] = json.dumps(new_attrs, ensure_ascii=False)
    conn.execute(f"UPDATE listings SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",
                 list(sets.values()) + [listing_id])
    return changes


# --- the description (§3.2, §3.6) -------------------------------------------------------- #
def _choose_text(row, ne_old, text, live, snapshot_id, captured_at):
    """§3.2: the text G18 reads — this capture's own description (a live capture; a replay only
    while the listing has no recorded G18 text), else the text recorded at the last read, else
    ``listings.notes`` (never a manual note, a search-card stub or a seed demo)."""
    if text is not None and _ne.source_excluded(None, text) is None and (live or not ne_old.get("text")):
        return {"text": text, "source_field": "description", "snapshot_id": snapshot_id,
                "captured_at": captured_at, "live": bool(live)}
    if isinstance(ne_old.get("text"), str) and ne_old["text"].strip():
        return {k: ne_old.get(k) for k in ("text", "source_field", "snapshot_id", "captured_at", "live")}
    notes = row["notes"] or ""
    if _ne.source_excluded(row["source"], notes) is None:
        return {"text": notes, "source_field": "notes", "snapshot_id": None,
                "captured_at": row["created_at"], "live": False}
    return None


def _llm_inputs(conn, ne_old, thash, text, unit, llm):
    """(reconcile status, gated LLM facts or None, the llm state to store) for THIS text.
    ``llm`` is the LLM half's hand-in (S6); without it a cached raw output of this text is
    re-gated at $0. A text change resets the state to 'not_read' (only a live capture marks a
    row 'owed', after its commit — S6)."""
    old = ne_old.get("llm") if isinstance(ne_old.get("llm"), dict) else {}
    state = dict(old) if old.get("text_hash") == thash else {"status": "not_read", "text_hash": thash}
    given = None
    if isinstance(llm, dict) and llm.get("text_hash") in (None, thash):
        status = llm.get("status") or "read"
        if status == "read":
            state = {"status": "read", "text_hash": thash,
                     "prompt_version": llm.get("prompt_version", _ne.PROMPT_VERSION),
                     "model": llm.get("model"), "raw": llm.get("raw"),
                     "at": llm.get("at") or utcnow_iso()}
            given = llm.get("facts")
        else:
            state = {**{k: v for k, v in llm.items() if k != "facts"}, "status": status,
                     "text_hash": thash}
    if not note_llm_enabled(conn):
        return "off", None, state
    status = state.get("status")
    if status == "read":
        if given is None:
            given = _ne.gate_llm(text, state.get("raw"), unit) if state.get("raw") is not None else []
        return "read", list(given), state
    return _LLM_TO_RECONCILE.get(status, "pending"), None, state


def _scored_value(target, d, rent):
    """The decision's value as the field stores it, or ``(None, why)``: a deposit stated in
    months becomes dollars at the CURRENT rent; a value of the wrong type is refused (I2)."""
    v = d.value
    if target == "security_deposit":
        if isinstance(v, dict) and v.get("months") is not None:
            if rent is None:
                return None, "no_rent"
            return round(float(v["months"]) * float(rent), 2), None
        if isinstance(v, dict) and v.get("dollars") is not None:
            return float(v["dollars"]), None
        return None, "untyped"
    kind = _ne.TARGET_KIND.get(target)
    if kind == "bool":
        return (v, None) if isinstance(v, bool) else (None, "untyped")
    if kind == "int":
        return (int(v), None) if isinstance(v, int) and not isinstance(v, bool) else (None, "untyped")
    if kind == "money":
        ok = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)) and v >= 0
        return (float(v), None) if ok else (None, "untyped")
    if kind == "category":
        return (v, None) if v in _ne.CATEGORY_VALUES.get(target, ()) else (None, "untyped")
    if kind == "fee_list":
        return (v, None) if isinstance(v, list) else (None, "untyped")
    return (v, None) if isinstance(v, str) and v.strip() else (None, "untyped")


def _text_entry(target, d, value, thash, llm_state, supersedes, rent, now):
    """The provenance entry of a value G18 writes (§3.6)."""
    with_llm = "llm" in (d.method or "")
    e = {"from": TEXT_SOURCE, "method": d.method, "quote": d.quote,
         "span": list(d.span) if d.span else None, "cue": list(d.cue) if d.cue else None,
         "rule": d.rule, "rules_version": _ne.RULES_VERSION,
         "prompt_version": llm_state.get("prompt_version") if with_llm else None,
         "model": llm_state.get("model") if with_llm else None,
         "inferred": bool(d.inferred), "label": d.label, "value": value, "text_hash": thash,
         "at": now, "supersedes": supersedes}
    if target == "security_deposit" and isinstance(d.value, dict) and d.value.get("months") is not None:
        e["months"], e["rent_at"] = d.value["months"], rent
    if d.detail:
        e["detail"] = d.detail
    return e


def _fact_record(d, value, rule_result):
    """One row of the facts panel (S7): the reading, its quote / highlight spans and badge."""
    spans = [list(s) for s in getattr(rule_result, "spans", ()) or ()] if isinstance(rule_result, _ne.Fact) \
        else ([list(d.span)] if d.span else [])
    rec = {"value": d.value, "method": d.method, "outcome": d.outcome, "quote": d.quote,
           "span": list(d.span) if d.span else None, "cue": list(d.cue) if d.cue else None,
           "spans": spans, "rule": d.rule, "inferred": bool(d.inferred), "label": d.label,
           "detail": d.detail, "badge": d.badge, "status": None}
    if value is not None and not same_value(value, d.value):
        rec["stored_as"] = value
    if d.outcome == "conflict":
        rec.update({"conflict": d.conflict, "rule_value": d.rule_value,
                    "llm": d.llm.to_dict() if d.llm else None, "abstained": d.abstained})
    return rec


def _fee_conflict(stored, read) -> bool:
    """other_move_in_fees by membership (§3.6): a fee the text names with a different amount
    than the stored schedule's is a conflict; a fee the schedule lacks is never appended."""
    have = {str(f.get("label") or "").strip().lower(): f.get("amount")
            for f in (stored if isinstance(stored, list) else []) if isinstance(f, dict)}
    for f in read if isinstance(read, list) else []:
        key = str(f.get("label") or "").strip().lower()
        if key in have and f.get("amount") is not None and have[key] is not None \
                and not same_value(have[key], f.get("amount")):
            return True
    return False


def _latest_payload(conn, listing_id) -> dict:
    row = conn.execute("SELECT raw_json FROM listing_snapshots WHERE listing_id = ? ORDER BY id DESC "
                       "LIMIT 1", (listing_id,)).fetchone()
    try:
        p = json.loads(row["raw_json"]) if row is not None else {}
    except (TypeError, ValueError):
        p = {}
    return p if isinstance(p, dict) else {}


def _conflict_key(c):
    return (c.get("target"), c.get("kind"), json.dumps(c.get("text"), sort_keys=True, default=str),
            json.dumps(c.get("kept"), sort_keys=True, default=str))


def _strip_times(ne_):
    out = {k: v for k, v in ne_.items() if k != "read_at"}
    return json.dumps(out, sort_keys=True, default=str)


def apply_note_evidence(conn, listing_id, text=None, live=False, llm=None, *, snapshot_id=None,
                        captured_at=None, log=True, photos=True, only=None) -> dict:
    """G18 §3.6 — read ONE listing's description and write what it states into the scored
    fields (columns or attributes, where ``get_field`` reads them), under the ladder, the
    currency rule and the human lock.

    ``text`` is this capture's own ``parsed['description']`` (§3.2); ``live`` marks a capture
    a person just made. A replay (``live=False``) reads its text only while the listing has no
    recorded G18 text, so it never refreshes or retracts what a live capture read. With no
    text in hand the recorded text (else ``listings.notes`` — never a manual note, a search
    stub or a seed demo) is read again: that is how a rent change recomputes a deposit stated
    in months, and how a new RULES_VERSION re-gates the cached LLM output at $0.

    ``llm`` is the LLM half's result for THIS text (S6 — this function never calls a model):
    ``{"status": "read", "raw": <parsed output>, "facts": [LLMFact] (optional; else gated
    here), "model", "prompt_version", "text_hash"}``, or ``{"status": "owed" | "failed" |
    "unavailable", ...}``; a hand-in for another ``text_hash`` is ignored.

    Write policy per target (§3.6): unknown -> fill; G18's own still-current value ->
    refresh, or retract (restoring the flat ``supersedes`` value and entry, else unknown) when
    the text changed or the LLM vetoed; G18's value changed since by someone else -> kept, its
    entry moved to ``note_evidence.superseded``, a disagreeing reading becomes a conflict;
    laundry in_building from amenities -> upgraded to a stated in_unit (D5); any other known
    value (derived, structured, parsed at intake) -> kept, a contradiction becomes a conflict;
    a hand-set value -> never touched (a suggestion). A text subway minute count fills only a
    listing with no coordinates and no StreetEasy row.

    G20 (D6, the photos are the text's equal): a value the PHOTOS hold that the text contradicts is
    not kept as a stronger source's would be — the photo pass decides (the field goes unknown with a
    dispute); a field an open photo dispute left unknown is not refilled from a reading that still
    disagrees. ``photos`` re-applies the stored photo record at $0 after a write, so the two writers
    settle in one pass (``apply_listing_evidence`` does that itself, after the derivation).
    ``only`` (a set of targets) re-decides just those targets — every other target keeps its stored
    value, fact, rejections and conflicts as they were (the photo pass's $0 settle, an Undo).

    Writes nothing when nothing changes. ``log`` appends ONE decision_log entry when a field
    changed or a conflict opened. Returns ``{listing_id, read, changes: {target: [prior, new,
    method, rule]}, conflicts_new, skipped, llm_status, wrote}``."""
    report = {"listing_id": listing_id, "read": False, "changes": {}, "conflicts_new": [],
              "skipped": None, "llm_status": None, "wrote": False}
    row = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
    if row is None:
        return report
    attrs = _load_attrs(row["attributes"])
    if attrs is None:
        return report                         # an unreadable bag is never rewritten
    ne_old = attrs.get("note_evidence") if isinstance(attrs.get("note_evidence"), dict) else {}
    if captured_at is None and live and text is not None:
        captured_at = utcnow_iso()
    if captured_at is None and snapshot_id is not None:
        snap = conn.execute("SELECT captured_at FROM listing_snapshots WHERE id = ?",
                            (snapshot_id,)).fetchone()
        captured_at = snap["captured_at"] if snap is not None else None
    src = _choose_text(row, ne_old, text, live, snapshot_id, captured_at)
    if src is None:
        return report
    txt = src["text"]
    thash = _ne.text_hash(txt)
    if ne_old.get("text_hash") == thash:      # the same text: it was first captured back then
        src.update({k: ne_old.get(k) for k in ("source_field", "snapshot_id", "captured_at")})
        src["live"] = bool(ne_old.get("live")) or src["live"]
    unit = _unit_number(conn, row["unit_id"])
    reading = _ne.read_rules(txt, unit)
    llm_status, llm_facts, llm_state = _llm_inputs(conn, ne_old, thash, txt, unit, llm)
    decisions = _ne.reconcile(reading, llm_facts, llm_status)
    report.update({"read": True, "skipped": reading.skipped, "llm_status": llm_status})

    now = utcnow_iso()
    new_attrs = dict(attrs)
    derived = dict(attrs["derived"]) if isinstance(attrs.get("derived"), dict) else {}
    col_sets, changes, facts, rejected, conflicts = {}, {}, {}, [], []
    superseded = [e for e in (ne_old.get("superseded") or []) if isinstance(e, dict)]
    rent = float(row["rent"]) if _known_value("rent", row["rent"]) else None
    has_coords = listing_coords(conn, row["unit_id"], attrs) is not None
    has_transit = nearest_station(conn, row["unit_id"]) is not None
    payload = {}

    def put(t, value, entry):
        if t in _ne.ATTRIBUTE_TARGETS:
            if value is None:
                new_attrs.pop(t, None)
            else:
                new_attrs[t] = value
        else:
            col_sets[t] = _UNKNOWN_COLUMN.get(t) if value is None else _column_value(t, value)
        if entry is None:
            derived.pop(t, None)
        else:
            derived[t] = entry

    def restore(t, entry):
        sup = entry.get("supersedes")
        # G20: a superseded PHOTO value is the text's equal, never restored blindly — the photo pass that
        # follows every write re-applies what the photos still say (a rejected answer stays out).
        if isinstance(sup, dict) and sup.get("from") not in (TEXT_SOURCE, PHOTO_SOURCE) \
                and not is_unknown(t, sup.get("value")):
            put(t, sup["value"], dict(sup))
            return sup["value"]
        put(t, None, None)
        return None if t in _ne.ATTRIBUTE_TARGETS else _UNKNOWN_COLUMN.get(t)

    def kept_from(entry, t, stored):
        if entry is not None and is_current(entry, stored):
            src_ = entry.get("from")
            return ("derived" if src_ in DERIVED_SOURCES else "structured" if src_ == STRUCTURED_SOURCE
                    else "derived"), _KEPT_FROM.get(src_, f"from {src_}")
        if not payload:
            payload.update(_latest_payload(conn, listing_id) or {"_": None})
        seen = payload.get(t)
        if seen is not None:
            seen = _shown(t, _column_value(t, seen)) if t not in _ne.ATTRIBUTE_TARGETS else seen
            if same_value(seen, stored):
                return "structured", _KEPT_FROM[STRUCTURED_SOURCE]
        return "intake_no_provenance", "recorded at intake, source not recorded"

    def conflict(t, d, kind, stored, from_text, read_value=None):
        c = {"target": t, "kind": kind, "text": read_value, "kept": stored, "kept_from": from_text,
             "quote": d.quote, "span": list(d.span) if d.span else None, "rule": d.rule,
             "method": d.method, "reason": d.conflict or d.abstained}
        if kind == "reading":
            c.update({"rule_value": d.rule_value, "llm_value": d.llm.value if d.llm else None})
        conflicts.append(c)
        return "conflict"

    old_facts = ne_old.get("facts") if isinstance(ne_old.get("facts"), dict) else {}
    for t in _ne.TARGETS:
        if only is not None and t not in only:   # not re-decided: carried exactly as stored
            if isinstance(old_facts.get(t), dict):
                facts[t] = old_facts[t]
            rejected.extend(r for r in ne_old.get("rejected") or [] if isinstance(r, dict) and r.get("target") == t)
            conflicts.extend(dict(c) for c in ne_old.get("conflicts") or []
                             if isinstance(c, dict) and c.get("target") == t)
            continue
        d = decisions.get(t)
        stored = _field_value(row, attrs, t)
        entry = provenance(attrs, t)
        accept = d is not None and d.outcome == "accept"
        v, why = _scored_value(t, d, rent) if accept else (None, None)
        if d is not None and d.outcome in ("accept", "conflict"):
            facts[t] = _fact_record(d, v, reading.results.get(t))
        if d is not None:
            if d.outcome == "none" and d.abstained:
                rejected.append({"target": t, "by": "rules", "reason": d.abstained, "quote": d.quote,
                                 "span": list(d.span) if d.span else None})
            for r in d.rejections:
                rejected.append({"target": r.target, "by": "llm", "reason": r.reason or r.status,
                                 "quote": r.quote, "value": r.raw_value, "status": r.status})
        state = None
        if human_locked(attrs, t):
            if accept and v is not None and not same_value(stored, v):
                record_suggestion(new_attrs, t, stored, v, TEXT_SOURCE, now)
            state = "locked"
        elif t == "subway_walk_min" and (has_coords or has_transit) and accept:
            state = "outranked"               # the map / StreetEasy decide (§3.7)
        else:
            ours = entry is not None and entry.get("from") == TEXT_SOURCE
            changed_since = False
            if ours and not is_current(entry, stored):
                # The currency rule: someone else changed the field since G18 wrote it.
                superseded.append(entry)
                derived.pop(t, None)
                ours, entry, changed_since = False, None, True
            if ours:
                if accept and v is not None:
                    new = _text_entry(t, d, v, thash, llm_state, entry.get("supersedes"), rent, now)
                    if not same_value(stored, v):
                        put(t, v, new)
                        changes[t] = [stored, v, d.method, d.rule]
                    elif not _same_entry(entry, new):
                        derived[t] = new
                    state = "applied"
                else:
                    restored = restore(t, entry)
                    changes[t] = [stored, restored, "retract", entry.get("rule")]
                    if d is not None and d.outcome == "conflict":
                        state = conflict(t, d, "reading", restored, None)
                    else:
                        state = why
            elif is_unknown(t, stored):
                disp = _pe.text_dispute(attrs, t)
                if accept and v is not None and disp is not None and _against(t, disp.get("photos"), v):
                    state = "disputed"        # G20 D6: the photos say otherwise; unknown until settled
                elif accept and v is not None:
                    put(t, v, _text_entry(t, d, v, thash, llm_state, None, rent, now))
                    changes[t] = [stored, v, d.method, d.rule]
                    state = "applied"
                elif d is not None and d.outcome == "conflict":
                    state = conflict(t, d, "reading", stored, None)
                else:
                    state = why
            else:
                held = entry if is_current(entry, stored) else None
                if changed_since:
                    kind, from_text = "changed_since", "changed after the description was read"
                else:
                    kind, from_text = kept_from(held, t, stored)
                if accept and v is not None:
                    if same_value(stored, v):
                        state = "agrees"
                    elif t == "laundry" and held is not None and held.get("from") in ("amenities", PHOTO_SOURCE) \
                            and stored == "in_building" and v == "in_unit":
                        # D5: a more specific statement upgrades a derived value; kept under supersedes.
                        put(t, v, _text_entry(t, d, v, thash, llm_state, _flat(held), rent, now))
                        changes[t] = [stored, v, d.method, d.rule]
                        state = "applied"
                    elif t == "laundry" and {stored, v} == {"in_unit", "in_building"}:
                        state = "kept"        # same direction, no contradiction
                    elif held is not None and held.get("from") == PHOTO_SOURCE:
                        state = "photos"      # G20 D6: equal rungs; the photo pass below settles it
                    elif t == "utilities_included":
                        state = "kept"        # free text, display only
                    elif t == "other_move_in_fees":
                        state = conflict(t, d, kind, stored, from_text, v) if _fee_conflict(stored, v) \
                            else "kept"
                    else:
                        state = conflict(t, d, kind, stored, from_text, v)
                elif d is not None and d.outcome == "conflict":
                    state = conflict(t, d, "reading", stored, from_text)
                else:
                    state = why
        if t in facts:
            facts[t]["status"] = state

    old_conflicts = {_conflict_key(c): c for c in (ne_old.get("conflicts") or []) if isinstance(c, dict)}
    for c in conflicts:
        prev = old_conflicts.get(_conflict_key(c))
        c["at"] = prev.get("at") if prev and prev.get("at") else now
        if prev is None:
            report["conflicts_new"].append(c)
    ne_new = {"text": txt, "source_field": src["source_field"], "snapshot_id": src["snapshot_id"],
              "text_hash": thash, "captured_at": src["captured_at"], "live": bool(src["live"]),
              "rules_version": _ne.RULES_VERSION, "skipped": reading.skipped,
              "other_unit": reading.other_unit, "facts": facts,
              "display": [f.to_dict() for f in reading.display], "rejected": rejected,
              "conflicts": conflicts, "superseded": superseded[-SUPERSEDED_CAP:], "llm": llm_state,
              "read_at": now}
    new_attrs["note_evidence"] = ne_old if ne_old and _strip_times(ne_old) == _strip_times(ne_new) \
        else ne_new
    if derived or "derived" in attrs:
        new_attrs["derived"] = derived
    report["changes"] = changes
    if not col_sets and json.dumps(new_attrs, sort_keys=True, default=str) == \
            json.dumps(attrs, sort_keys=True, default=str):
        return report                         # a run that changes nothing writes nothing
    sets = dict(col_sets)
    sets["attributes"] = json.dumps(new_attrs, ensure_ascii=False)
    conn.execute(f"UPDATE listings SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",
                 list(sets.values()) + [listing_id])
    report["wrote"] = True
    if log and (changes or report["conflicts_new"]):
        _log(conn, NOTE_EVENT, _evidence_summary(listing_id, changes, report["conflicts_new"]),
             payload={"changes": changes, "conflicts": report["conflicts_new"], "text_hash": thash,
                      "live": bool(live), "rules_version": _ne.RULES_VERSION},
             listing_id=listing_id)
    if photos and _pe.record(new_attrs):
        report["photo"] = apply_photo_evidence(conn, listing_id, None, log=log)
    return report


def _evidence_summary(listing_id, changes, conflicts_new) -> str:
    parts = [f"{_ne.TARGET_LABELS.get(t, t.replace('_', ' '))} {_ne.show_value(p, t)} → {_ne.show_value(n, t)}"
             for t, (p, n, *_rest) in sorted(changes.items())]
    text = f"Listing {listing_id}: " + ("; ".join(parts) if parts else "no field changed")
    if conflicts_new:
        text += (f"; {len(conflicts_new)} disagreement(s) with stored values shown ("
                 + ", ".join(sorted({_ne.TARGET_LABELS.get(c['target'], c['target']) for c in conflicts_new}))
                 + ")")
    return (text + " (read from the listing description / map position).")[:500]


def _evidence_state(conn, listing_id):
    row = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
    if row is None:
        return None
    attrs = _load_attrs(row["attributes"]) or {}
    derived = attrs.get("derived") if isinstance(attrs.get("derived"), dict) else {}
    return {"values": {t: _field_value(row, attrs, t) for t in EVIDENCE_FIELDS}, "derived": derived}


def _evidence_diff(before, after, note_changes=None) -> dict:
    """``{field: [prior, new, method, rule]}`` between two evidence states; the method is the
    holding source ('rule' / 'llm' / 'rule+llm' for the text, else its ``from``) or 'retract'."""
    out = {}
    for t in EVIDENCE_FIELDS:
        a, b = before["values"].get(t), after["values"].get(t)
        if same_value(a, b) or (is_unknown(t, a) and is_unknown(t, b)):
            continue
        if note_changes and t in note_changes:
            out[t] = list(note_changes[t])
            continue
        e = after["derived"].get(t)
        if isinstance(e, dict) and is_current(e, b):
            how = e.get("method") if e.get("from") == TEXT_SOURCE else e.get("from")
            out[t] = [a, b, how, e.get("rule")]
        else:
            out[t] = [a, b, "retract" if is_unknown(t, b) else None, None]
    return out


def apply_listing_evidence(conn, listing_id, text=None, live=False, llm=None, *, derive=True,
                           snapshot_id=None, captured_at=None, log=True) -> dict:
    """G18 — the $0 evidence pass for ONE listing, on every path that touches it (§3.1): the
    G15.3 derivation (``derive``; detail ingest has just run it), the MTA map estimate, then
    the rules on its text (``apply_note_evidence``). ``log`` appends ONE decision_log entry
    when anything changed (the live paths). Returns ``{listing_id, changes, conflicts_new,
    note, wrote}`` — ``wrote`` tells the caller to rescore that listing."""
    before = _evidence_state(conn, listing_id)
    if before is None:
        return {"listing_id": listing_id, "changes": {}, "conflicts_new": [], "note": None,
                "wrote": False}
    derived = apply_derived_signals(conn, listing_id) if derive else []
    mta_changes = apply_mta_estimate(conn, listing_id)
    note = apply_note_evidence(conn, listing_id, text, live, llm, snapshot_id=snapshot_id,
                               captured_at=captured_at, log=False, photos=False)
    after = _evidence_state(conn, listing_id)
    changes = _evidence_diff(before, after, note["changes"])
    if log and (changes or note["conflicts_new"]):
        _log(conn, NOTE_EVENT, _evidence_summary(listing_id, changes, note["conflicts_new"]),
             payload={"changes": changes, "conflicts": note["conflicts_new"], "live": bool(live),
                      "rules_version": _ne.RULES_VERSION},
             listing_id=listing_id)
    # G20: then the stored photo answers, re-applied at $0 (an amenity or the text may have moved a
    # field; D6 is settled here). They ALWAYS log their own entry when they move something, after the
    # step above (I6) — an archive replay moving a photo-held field is a real change too.
    photo = apply_photo_evidence(conn, listing_id, None, log=True)
    return {"listing_id": listing_id, "changes": changes, "conflicts_new": note["conflicts_new"],
            "note": note, "photo": photo,
            "wrote": bool(changes or derived or mta_changes or note["wrote"] or photo["wrote"])}


# --- the one-time pass (§3.15) ----------------------------------------------------------- #
def g18_waiting(conn) -> list:
    """The earlier one-time passes G18 waits for, so text never lands before amenities."""
    return [label for key, label in ((G15_3_MARKER, "G15.3"), (G16_MARKER, "G16"))
            if conn.execute("SELECT 1 FROM settings WHERE key = ?", (key,)).fetchone() is None]


def g18_marker_version(conn):
    """The RULES_VERSION the one-time pass last ran with (None = never; 0 = unreadable)."""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (G18_MARKER,)).fetchone()
    if row is None:
        return None
    try:
        val = json.loads(row["value"])
    except (TypeError, ValueError):
        return 0
    return int(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else 0


def g18_due(conn) -> bool:
    """True while the one-time pass has not run with the current RULES_VERSION (a bump re-runs
    it — and its safety backup)."""
    ver = g18_marker_version(conn)
    return ver is None or ver < _ne.RULES_VERSION


def run_g18_migration(conn, force=False, backup=None) -> dict:
    """G18 §3.15 — the one-time pass (rules + map estimate, $0; it never calls an LLM, it
    re-gates a cached LLM output at $0). Gated by ``g18_note_evidence`` = RULES_VERSION, so a
    rules bump runs it again. DEFERS (``{"deferred": True, "waiting": [...]}``; nothing
    written, not a failure) until the G15.3 and G16 markers are set. In ONE transaction, for
    every listing: the amenity / station derivation, the map estimate and the rules on its
    recorded text or notes; then the marker, ``g18_rescore_pending`` when anything changed,
    and ONE decision_log 'migration' entry whose summary starts with "G18" and whose payload
    holds every listing's ``{field: [prior, new, method, rule]}``. A failure rolls back."""
    if not force and not g18_due(conn):
        return {"gated": True, "changed": 0}
    waiting = g18_waiting(conn)
    if waiting:
        return {"deferred": True, "waiting": waiting, "changed": 0}
    try:
        per_listing, counts, by_source = {}, {}, {"text": 0, "map": 0, "derived": 0, "retract": 0, "photos": 0}
        read = skipped = conflicts_open = 0
        for (lid,) in conn.execute("SELECT id FROM listings ORDER BY id").fetchall():
            res = apply_listing_evidence(conn, int(lid), derive=True, log=False)
            note = res["note"] or {}
            read += 1 if note.get("read") else 0
            skipped += 1 if note.get("skipped") else 0
            conflicts_open += len(res["conflicts_new"])
            photo = _photo_changes(res.get("photo"))
            conflicts_open += len((res.get("photo") or {}).get("conflicts_new") or [])
            if not res["changes"] and not photo:
                continue
            per_listing[str(lid)] = {**res["changes"], **{f"photos:{t}": c for t, c in photo.items()}}
            for t, (_p, _n, how, _r) in res["changes"].items():
                counts[t] = counts.get(t, 0) + 1
                src = ("retract" if how == "retract" else "map" if how == MTA_SOURCE
                       else "text" if how in ("rule", "llm", "rule+llm") else "derived")
                by_source[src] += 1
            for t in photo:                   # G20: what the photo pass moved in the same pass
                counts[t] = counts.get(t, 0) + 1
                by_source["photos"] += 1
        changed = len(per_listing)
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                     (G18_MARKER, json.dumps(_ne.RULES_VERSION)))
        if changed or conflicts_open:
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                         (G18_RESCORE_PENDING, json.dumps(True)))
        text_parts = ", ".join(f"{_ne.TARGET_LABELS.get(t, t)} {n}" for t, n in sorted(counts.items())
                               if t not in ("nearest_subway", "subway_lines"))
        _log(conn, "migration",
             f"G18 note evidence: {changed} listings gained or changed data ({text_parts or 'none'}); "
             f"{by_source['text']} values read from descriptions, {by_source['map']} subway values "
             f"estimated from map distance [estimate, {WALK_RULE}], {by_source['derived']} from "
             f"amenities / station rows, {by_source['retract']} retracted; {read} descriptions read "
             f"({skipped} skipped as non-residential); {conflicts_open} disagreements with stored "
             f"values shown. Rules v{_ne.RULES_VERSION}; no LLM call."
             + (f" Safety backup first: {backup['path']} ({backup['bytes']:,} bytes)."
                if backup else ""),
             payload={"rules_version": _ne.RULES_VERSION, "listings_changed": changed,
                      "counts": counts, "by_source": by_source, "per_listing": per_listing,
                      "descriptions_read": read, "skipped": skipped,
                      "conflicts_opened": conflicts_open, "walk_rule": WALK_RULE,
                      "forced": bool(force), "backup": dict(backup) if backup else None})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"gated": False, "changed": changed, "counts": counts, "by_source": by_source,
            "listings_changed": changed, "descriptions_read": read, "skipped": skipped,
            "conflicts_opened": conflicts_open, "per_listing": per_listing}


# --- rollback and audit (§3.16, §3.10) --------------------------------------------------- #
def retract_note_evidence(conn, method=None, dry_run=True) -> dict:
    """G18 §3.16 — the rollback tool's core. For every field whose CURRENT provenance is the
    listing text (or, without ``method``, the MTA estimate too) — never a hand-set one, never a
    value someone changed since — restore the flat ``supersedes`` value (when it is not itself a
    retracted source) or unknown. ``method='llm'`` retracts only values the LLM took part in.
    ``dry_run`` (the default) changes nothing; otherwise each listing gets a decision_log entry
    and the transaction is committed (the caller rescores ``listings``). Returns
    ``{listings: {id: {field: [prior, restored]}}, fields, dry_run, method}``."""
    sources = {TEXT_SOURCE} if method else {TEXT_SOURCE, MTA_SOURCE}
    out = {}
    for r in conn.execute("SELECT * FROM listings ORDER BY id").fetchall():
        attrs = _load_attrs(r["attributes"])
        derived = attrs.get("derived") if isinstance(attrs, dict) else None
        if not isinstance(derived, dict):
            continue
        new_attrs, derived, col_sets, changes = dict(attrs), dict(derived), {}, {}
        for t, e in sorted(derived.items()):
            if not isinstance(e, dict) or e.get("from") not in sources or t not in EVIDENCE_FIELDS:
                continue
            if method == "llm" and "llm" not in (e.get("method") or ""):
                continue
            stored = _field_value(r, attrs, t)
            if not is_current(e, stored):
                continue                      # currency: not ours any more
            sup = e.get("supersedes")
            value = sup.get("value") if isinstance(sup, dict) and sup.get("from") not in sources \
                and sup.get("from") != PHOTO_SOURCE and not is_unknown(t, sup.get("value")) else None
            if value is None:
                derived.pop(t)
            else:
                derived[t] = dict(sup)
            if t in _ne.ATTRIBUTE_TARGETS:
                if value is None:
                    new_attrs.pop(t, None)
                else:
                    new_attrs[t] = value
            else:
                col_sets[t] = _UNKNOWN_COLUMN.get(t) if value is None else _column_value(t, value)
            changes[t] = [stored, value]
        if not changes:
            continue
        out[int(r["id"])] = changes
        if dry_run:
            continue
        new_attrs["derived"] = derived
        sets = dict(col_sets)
        sets["attributes"] = json.dumps(new_attrs, ensure_ascii=False)
        conn.execute(f"UPDATE listings SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",
                     list(sets.values()) + [r["id"]])
        _log(conn, NOTE_EVENT,
             f"Listing {r['id']}: retracted {len(changes)} value(s) read from the "
             f"{'description by the LLM' if method == 'llm' else 'description / map estimate'} "
             f"({', '.join(sorted(changes))}); the value each replaced is restored, else unknown.",
             payload={"retracted": changes, "method": method or "all"}, listing_id=int(r["id"]))
        # G20: what the photos still say (and the Human rejected) is re-applied — never the text again
        apply_photo_evidence(conn, int(r["id"]), None, log=True, settle=False)
    if not dry_run:
        conn.commit()
    return {"listings": out, "fields": sum(len(c) for c in out.values()), "dry_run": bool(dry_run),
            "method": method or "all"}


def audit_note_conflicts(conn, kind="intake_no_provenance") -> list:
    """G18 §3.10 (D15) — READ-ONLY: the recorded conflicts of ``kind`` (default: a value parsed
    at intake with no provenance that the description contradicts), one row per conflict. One
    detector — the reconciler's — never a second one. Changes nothing."""
    rows = []
    for r in conn.execute("SELECT id, address, url, attributes FROM listings WHERE attributes LIKE ? "
                          "ORDER BY id", (f'%"{kind}"%',)).fetchall():
        attrs = _load_attrs(r["attributes"]) or {}
        ne_ = attrs.get("note_evidence") if isinstance(attrs.get("note_evidence"), dict) else {}
        for c in ne_.get("conflicts") or []:
            if isinstance(c, dict) and c.get("kind") == kind:
                rows.append({"listing_id": int(r["id"]), "address": r["address"], "url": r["url"],
                             "target": c.get("target"), "kept": c.get("kept"), "text": c.get("text"),
                             "quote": c.get("quote"), "opened_at": c.get("at")})
    return rows


# --- the correction control (§3.12, D14) ------------------------------------------------- #
CORRECTION_EVENT = "correction"            # decision_log event_type of a hand-set value / its undo
VERDICTS = ("confirm", "wrong", "unknown")
UNDO_REFUSED = "this value changed since; nothing was undone"
_VERDICT_WORDS = {"confirm": "confirmed the description's reading", "wrong": "the reading was wrong",
                  "unknown": "marked unknown"}


class CorrectionError(ValueError):
    """A correction that cannot be applied (an unknown fact or choice, a stale page)."""


def _scored_form(target, value, rent):
    """``value`` as its field stores it (a deposit in months becomes dollars at ``rent``), or None."""
    from types import SimpleNamespace

    if value is None:
        return None
    return _scored_value(target, SimpleNamespace(value=value), rent)[0]


def fact_reading(attrs, target, rent=None):
    """What the facts panel asks about for ``target`` — the description's reading in its scored
    form (the stored form of an accepted reading; for a rule-vs-AI disagreement the rule's
    reading, else the AI's), or None when there is none (or a deposit in months with no rent)."""
    ne_ = attrs.get("note_evidence") if isinstance(attrs, dict) else None
    facts = ne_.get("facts") if isinstance(ne_, dict) else None
    f = facts.get(target) if isinstance(facts, dict) else None
    if not isinstance(f, dict):
        return None
    if f.get("stored_as") is not None:
        return f["stored_as"]
    llm = f.get("llm") if isinstance(f.get("llm"), dict) else {}
    for v in (f.get("value"), f.get("rule_value"), llm.get("value")):
        if v is not None:
            return _scored_form(target, v, rent)
    return None


def reading_token(value) -> str:
    """A canonical text of a reading, carried by the correction form so a reading that changed
    after the page loaded is refused instead of being confirmed blind."""
    return json.dumps(value, sort_keys=True, default=str)


def _picked(target, raw, reading):
    """The value picked for a 'wrong' categorical / numeric reading, typed and range-checked."""
    kind = _ne.TARGET_KIND.get(target)
    raw = str(raw).strip()
    if kind == "category":
        if raw not in _ne.CATEGORY_VALUES.get(target, ()):
            raise CorrectionError("not one of this fact's values")
        val = raw
    elif kind == "int":
        try:
            val = int(raw)
        except ValueError:
            raise CorrectionError("not a whole number") from None
        lo, hi = _ne.INT_RANGE.get(target, (0, 10 ** 6))
        if not lo <= val <= hi:
            raise CorrectionError("out of range")
    elif kind in ("money", "deposit"):
        try:
            val = float(raw.replace("$", "").replace(",", ""))
        except ValueError:
            raise CorrectionError("not an amount") from None
        if not math.isfinite(val) or val < 0 or val > _ne.MONEY_MAX:
            raise CorrectionError("out of range")
    else:
        raise CorrectionError("this fact takes no picked value")
    if same_value(val, reading):
        raise CorrectionError("the picked value is the reading itself")
    return val


def _write_field(attrs_out, col_sets, target, value):
    """Put ``value`` (None / an unknown sentinel = unknown) into ``target``'s real field."""
    if target in _ne.ATTRIBUTE_TARGETS:
        if is_unknown(target, value):
            attrs_out.pop(target, None)
        else:
            attrs_out[target] = value
    else:
        col_sets[target] = _UNKNOWN_COLUMN.get(target) if is_unknown(target, value) \
            else _column_value(target, value)


def _save(conn, listing_id, col_sets, attrs_out):
    sets = dict(col_sets)
    sets["attributes"] = json.dumps(attrs_out, ensure_ascii=False)
    conn.execute(f"UPDATE listings SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",
                 list(sets.values()) + [listing_id])


# The paired fee fields (VERIFY V4-3). One description reading writes BOTH "broker fee $0" and
# "no-fee status yes". A person who corrects one of them must not leave the other standing on
# that same reading, so the partner follows: it becomes a hand-set value tied to this correction
# (``verdict: 'paired'``, ``paired_with``) and the same Undo restores both. Only a partner the
# listing text still holds (current) follows; a page or hand value is never touched.
FEE_PAIR = {"tenant_broker_fee": "is_no_fee", "is_no_fee": "tenant_broker_fee"}
PAIRED_VERDICT = "paired"


def _pair_correction(row, attrs, target, new):
    """``(partner, value)`` when setting ``target`` to ``new`` must move its fee partner too,
    else None: a fee of $0 = no-fee yes, a fee above $0 = no-fee no, an unknown fee = unknown;
    no-fee yes = a $0 fee, no-fee no or unknown = an unknown fee (a stated amount above $0 already
    agrees with "no")."""
    partner = FEE_PAIR.get(target)
    if partner is None:
        return None
    held = _field_value(row, attrs, partner)
    entry = provenance(attrs, partner)
    if entry is None or entry.get("from") != TEXT_SOURCE or not is_current(entry, held):
        return None
    if target == "tenant_broker_fee":
        want = None if new is None else float(new) == 0.0
    elif new is True:
        want = 0.0
    elif new is False and isinstance(held, (int, float)) and not isinstance(held, bool) and held > 0:
        return None
    else:
        want = None
    if (want is None and is_unknown(partner, held)) or (want is not None and same_value(want, held)):
        return None
    return partner, want


def correct_fact(conn, listing_id, target, verdict, value=None, *, seen=None, when=None) -> dict:
    """G18 §3.12 (D14) — a person sets ``target`` by hand from the facts panel.

    ``verdict`` 'confirm' = the description's reading is right (it is locked as read); 'wrong' =
    it is not: a boolean takes the opposite value, a category / number takes the picked
    ``value`` when one was picked, else becomes a hand-set UNKNOWN — never an invented
    complement (a wrong 'in-unit' never becomes 'none'); 'unknown' = a hand-set unknown.
    ``seen`` (``reading_token`` of the reading the page showed) refuses a reading that changed
    since the page loaded.

    Stored: the value in its real field AND ``attributes.derived[target] = {from: 'human',
    value, verdict, prior, at}`` — every writer then leaves it alone (``human_locked``).
    ``prior`` = ``{value, entry, conflicts, fact_status}`` is exactly what Undo restores. The
    target's open conflicts close (they move into ``prior``; decision_log keeps them, I6), and so
    do the photos' (G20: ``prior.photo``). One ``correction`` decision_log entry. Never commits.
    Raises ``CorrectionError``."""
    if target not in _ne.TARGETS:
        raise CorrectionError("not a fact read from the description")
    if verdict not in VERDICTS:
        raise CorrectionError("not a valid choice")
    row = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
    if row is None:
        raise CorrectionError("no such listing")
    attrs = _load_attrs(row["attributes"])
    if attrs is None:
        raise CorrectionError("this listing's stored data could not be read")
    stored = _field_value(row, attrs, target)
    rent = float(row["rent"]) if _known_value("rent", row["rent"]) else None
    reading = fact_reading(attrs, target, rent)
    if reading is None and not is_unknown(target, stored):
        reading = stored
    if seen is not None and seen != reading_token(reading):
        raise CorrectionError("the reading changed since the page was loaded")
    kind = _ne.TARGET_KIND.get(target)
    if verdict == "confirm":
        if is_unknown(target, reading):
            raise CorrectionError("there is no reading to confirm")
        new = reading
    elif verdict == "wrong":
        if kind == "bool":
            if not isinstance(reading, bool):
                raise CorrectionError("there is no yes/no reading to reverse")
            new = not reading
        else:
            new = _picked(target, value, reading) if value not in (None, "") else None
    else:
        new = None
    now = when or utcnow_iso()
    pair = _pair_correction(row, attrs, target, new)
    attrs_out = dict(attrs)
    derived = dict(attrs["derived"]) if isinstance(attrs.get("derived"), dict) else {}
    ne_ = dict(attrs["note_evidence"]) if isinstance(attrs.get("note_evidence"), dict) else {}
    conflicts = [c for c in (ne_.get("conflicts") or []) if isinstance(c, dict)]
    facts = dict(ne_["facts"]) if isinstance(ne_.get("facts"), dict) else {}
    col_sets, closed_by = {}, {}
    for t, v, how in [(target, new, verdict)] + ([(pair[0], pair[1], PAIRED_VERDICT)] if pair else []):
        closed_by[t] = [c for c in conflicts if c.get("target") == t]
        entry = {"from": HUMAN_SOURCE, "value": v, "verdict": how,
                 "prior": {"value": _field_value(row, attrs, t), "entry": provenance(attrs, t),
                           "conflicts": closed_by[t],
                           "fact_status": facts[t].get("status") if isinstance(facts.get(t), dict) else None},
                 "at": now}
        photo_prior = _pe.close_for_hand(attrs_out, t)
        if photo_prior is not None:
            entry["prior"]["photo"] = photo_prior
        if pair:
            entry.update({"paired": pair[0]} if t == target else {"paired_with": target})
        derived[t] = entry
        if isinstance(facts.get(t), dict):
            facts[t] = {**facts[t], "status": "locked"}
        _write_field(attrs_out, col_sets, t, v)
    closed = closed_by[target]
    attrs_out["derived"] = derived
    if ne_:
        if any(closed_by.values()):
            ne_["conflicts"] = [c for c in conflicts if c.get("target") not in closed_by]
        if facts:
            ne_["facts"] = facts
        attrs_out["note_evidence"] = ne_
    _save(conn, listing_id, col_sets, attrs_out)
    label = _ne.TARGET_LABELS.get(target, target)
    paired = None
    if pair:
        paired = {"target": pair[0], "value": pair[1], "prior": _field_value(row, attrs, pair[0]),
                  "closed_conflicts": closed_by[pair[0]]}
    _log(conn, CORRECTION_EVENT,
         f"Listing {listing_id}: {label} set by hand to {_ne.show_value(new, target)} "
         f"({_VERDICT_WORDS[verdict]}); it was {_ne.show_value(stored, target)}"
         + (f"; {len(closed)} disagreement(s) with the description closed" if closed else "")
         + (f"; {_ne.TARGET_LABELS.get(pair[0], pair[0])} set to {_ne.show_value(pair[1])} to match "
            f"(it was {_ne.show_value(paired['prior'])})" if pair else "") + ".",
         payload={"target": target, "verdict": verdict, "value": new, "prior": stored,
                  "reading": reading, "closed_conflicts": closed, "paired": paired, "at": now},
         listing_id=listing_id)
    _reapply_photos(conn, listing_id, now)   # G20: e.g. a corrected floor moves D19
    return {"listing_id": listing_id, "target": target, "verdict": verdict, "value": new,
            "prior": stored, "closed": len(closed), "paired": pair[0] if pair else None, "at": now}


def undo_fact_correction(conn, listing_id, target, at, *, when=None) -> dict:
    """G18 §3.12 — Undo a hand-set value: a COMPARE-AND-SWAP. Only while the field still holds
    the hand-set value AND its provenance is still that correction (``at``) does it restore the
    prior value AND its prior provenance entry, reopen the conflicts the correction closed and
    log one ``correction`` entry; otherwise nothing changes and the result says
    "this value changed since; nothing was undone". Never commits.
    Returns ``{ok, reason, listing_id, target, value}`` — ``value`` the field's value at the end; on
    success also ``restored`` (the prior value put back) and ``moved`` (the current description or the
    photo answers, applied again afterwards, changed it)."""
    out = {"ok": False, "reason": UNDO_REFUSED, "listing_id": listing_id, "target": target, "value": None}
    if target not in _ne.TARGETS:
        return out
    row = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
    attrs = _load_attrs(row["attributes"]) if row is not None else None
    if attrs is None:
        return out
    entry = provenance(attrs, target)
    if (isinstance(entry, dict) and entry.get("from") == HUMAN_SOURCE
            and entry.get("verdict") == PAIRED_VERDICT and entry.get("paired_with") in FEE_PAIR
            and at and entry.get("at") == at):
        # a value that followed its fee partner is undone with that partner's correction
        return undo_fact_correction(conn, listing_id, entry["paired_with"], at, when=when)
    stored = _field_value(row, attrs, target)
    if entry is None or entry.get("from") != HUMAN_SOURCE or not at or entry.get("at") != at:
        return out                              # the provenance moved
    held = is_unknown(target, stored) if entry.get("value") is None else same_value(entry.get("value"), stored)
    prior = entry.get("prior")
    if not held or not isinstance(prior, dict):
        return out                              # the value moved (or there is nothing to restore)
    undo = [(target, prior)]
    partner = entry.get("paired")
    p_entry = provenance(attrs, partner) if partner in FEE_PAIR else None
    if (isinstance(p_entry, dict) and p_entry.get("from") == HUMAN_SOURCE
            and p_entry.get("verdict") == PAIRED_VERDICT and p_entry.get("paired_with") == target
            and p_entry.get("at") == at and isinstance(p_entry.get("prior"), dict)):
        p_stored = _field_value(row, attrs, partner)
        if (is_unknown(partner, p_stored) if p_entry.get("value") is None
                else same_value(p_entry.get("value"), p_stored)):
            undo.append((partner, p_entry["prior"]))      # the partner still follows: restore it too
    attrs_out = dict(attrs)
    derived = dict(attrs["derived"])
    ne_ = dict(attrs["note_evidence"]) if isinstance(attrs.get("note_evidence"), dict) else {}
    conflicts = [c for c in (ne_.get("conflicts") or []) if isinstance(c, dict)]
    facts = dict(ne_["facts"]) if isinstance(ne_.get("facts"), dict) else {}
    col_sets = {}
    for t, pr in undo:
        if isinstance(pr.get("entry"), dict):
            derived[t] = pr["entry"]
        else:
            derived.pop(t, None)
        have = {_conflict_key(c) for c in conflicts}
        conflicts += [c for c in pr.get("conflicts") or []
                      if isinstance(c, dict) and _conflict_key(c) not in have]
        if isinstance(facts.get(t), dict):
            facts[t] = {**facts[t], "status": pr.get("fact_status")}
        _pe.reopen_after_undo(attrs_out, t, pr.get("photo"))
        _write_field(attrs_out, col_sets, t, pr.get("value"))
    attrs_out["derived"] = derived
    if ne_:
        ne_["conflicts"] = conflicts
        if facts:
            ne_["facts"] = facts
        attrs_out["note_evidence"] = ne_
    _save(conn, listing_id, col_sets, attrs_out)
    prior_entry = prior.get("entry") if isinstance(prior.get("entry"), dict) else {}
    restored_pair = None
    if len(undo) > 1:
        restored_pair = {"target": undo[1][0], "restored": undo[1][1].get("value")}
    _log(conn, CORRECTION_EVENT,
         f"Listing {listing_id}: undid the hand-set {_ne.TARGET_LABELS.get(target, target)} "
         f"({_ne.show_value(entry.get('value'), target)}); {_ne.show_value(prior.get('value'), target)} and its "
         "earlier source are back"
         + (f", and {_ne.TARGET_LABELS.get(undo[1][0], undo[1][0])} is "
            f"{_ne.show_value(undo[1][1].get('value'))} again" if restored_pair else "")
         + "; the current description" + (" and photo answers are" if _pe.record(attrs_out) else " is")
         + " then applied to it again.",
         payload={"target": target, "undo_of": at, "restored": prior.get("value"),
                  "restored_from": prior_entry.get("from"),
                  "reopened_conflicts": sum(len(pr.get("conflicts") or []) for _t, pr in undo),
                  "restored_pair": restored_pair, "at": when or utcnow_iso()},
         listing_id=listing_id)
    # The restored entry is what the description said THEN: G18 re-decides the undone field(s) against
    # what it says NOW (a recapture may have changed it), then — G20 — the photo record is re-applied
    # from what the photos say now (never a snapshot).
    if ne_:
        apply_note_evidence(conn, listing_id, log=True, photos=False, only={t for t, _pr in undo})
    _reapply_photos(conn, listing_id, when)
    row = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
    now_attrs = _load_attrs(row["attributes"]) if row is not None else None
    final = _field_value(row, now_attrs, target) if now_attrs is not None else prior.get("value")
    out.update(ok=True, reason=None, value=final, restored=prior.get("value"),
               moved=not (same_value(final, prior.get("value"))
                          or (is_unknown(target, final) and is_unknown(target, prior.get("value")))))
    return out


# --- G20: what the photos answer (§3.6) -------------------------------------------------- #
# The photos are one more source on the SAME ladder: human > structured page field / amenity slug
# > the listing text = the photos > nothing. Approving a photo answer is a hand-set value (D20:
# ``confirm_photo_answer`` writes ``{from: 'human'}``, undone by ``undo_fact_correction``), so no
# "approved" rung exists. The writer never reads a photo: the vision job (``nest/vision/photo_answers``)
# hands in ``answers.aggregate`` and the media_vision ids; everything else is re-applied at $0 from the
# record ``attributes.photo_evidence`` (``rollup=None``).
PHOTO_SOURCE = _pe.SOURCE
PHOTO_EVENT = _pe.EVENT
_PHOTO_READ_KEYS = ("engine", "model", "engine_version", "read_at", "photos", "light")
_TEXT_KEPT_FROM = "from the listing text"


def _text_says(attrs, target):
    """The description's ACCEPTED reading of ``target``, typed as the field stores it, else None.
    D6 compares the photos with it whether or not it holds the field right now."""
    ne_ = attrs.get("note_evidence") if isinstance(attrs, dict) else None
    facts = ne_.get("facts") if isinstance(ne_, dict) else None
    f = facts.get(target) if isinstance(facts, dict) else None
    if not isinstance(f, dict) or f.get("outcome") != "accept":
        return None
    v = f.get("stored_as") if f.get("stored_as") is not None else f.get("value")
    v = _scored_form(target, v, None)
    return None if is_unknown(target, v) else v


def _text_quote(attrs, target):
    ne_ = attrs.get("note_evidence") if isinstance(attrs, dict) else None
    f = (ne_.get("facts") or {}).get(target) if isinstance(ne_, dict) and isinstance(ne_.get("facts"), dict) else None
    return f.get("quote") if isinstance(f, dict) else None


def _compatible(target, a, b) -> bool:
    """Laundry in-unit vs in-building: the same direction, never a contradiction."""
    return target == "laundry" and a != b and {a, b} <= _pe.COMPATIBLE


def _against(target, text_value, value) -> bool:
    """Does the description's reading contradict the photos' value (D6)?"""
    return (text_value is not None and not same_value(text_value, value)
            and not _compatible(target, text_value, value))


def _walkup_limit(conn) -> float:
    """D19's floor: the high walk-up deal-breaker's own limit (the Preferences setting, read the way
    ``nyc_rules.is_high_walkup`` reads it — any finite number, else the default), never above 5."""
    row = conn.execute("SELECT value FROM settings WHERE key = 'walkup_floor_limit'").fetchone()
    try:
        val = json.loads(row["value"]) if row is not None else None
    except (TypeError, ValueError):
        val = None
    ok = isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))
    return min(float(val), _pe.HIGH_WALKUP_FLOOR) if ok else _pe.HIGH_WALKUP_FLOOR


def _photo_changes(rep) -> dict:
    """Every field a photo pass moved, the description's refill after it included (``refilled``)."""
    if not isinstance(rep, dict):
        return {}
    return {**(rep.get("changes") or {}), **(rep.get("refilled") or {})}


def _reapply_photos(conn, listing_id, when=None, targets=None):
    """Re-apply ``listing_id``'s stored photo record at $0 when it has one (after a hand correction,
    its Undo, or a Preferences change): statuses, D6 and D19 follow the CURRENT state. ``targets``
    (an Undo): G18 first re-decides those fields, so a description entry the Undo restored as it was
    is refreshed to what the description says NOW before the photos compare against it."""
    row = conn.execute("SELECT attributes FROM listings WHERE id = ?", (listing_id,)).fetchone()
    attrs = _load_attrs(row["attributes"]) if row is not None else None
    if attrs is None or not _pe.record(attrs):
        return None
    if targets and isinstance(attrs.get("note_evidence"), dict):
        apply_note_evidence(conn, listing_id, log=True, photos=False, only=set(targets))
    return apply_photo_evidence(conn, listing_id, None, when=when, log=True)


def reapply_photo_records(conn, log=True) -> list:
    """Re-apply EVERY listing's stored photo record at $0 (e.g. after the walk-up limit changes: D19).
    Never commits; returns the ids of the listings that were rewritten."""
    out = []
    for (lid,) in conn.execute("SELECT id FROM listings WHERE attributes LIKE ? ORDER BY id",
                               ("%" + _pe.KEY + "%",)).fetchall():
        rep = apply_photo_evidence(conn, int(lid), None, log=log)
        if rep["wrote"] or (rep.get("text") or {}).get("wrote"):
            out.append(int(lid))
    return out


def _high_or_unknown_floor(floor, limit) -> bool:
    known = isinstance(floor, (int, float)) and not isinstance(floor, bool) and math.isfinite(float(floor))
    return not known or floor >= limit


def _photo_conflict_key(c):
    return (c.get("target"), c.get("kind"), json.dumps(c.get("photos"), sort_keys=True, default=str),
            json.dumps(c.get("kept"), sort_keys=True, default=str))


def apply_photo_evidence(conn, listing_id, rollup=None, *, engine=None, model=None, engine_version=None,
                         mv_ids=None, read_at=None, when=None, log=True, settle=True) -> dict:
    """G20 §3.6 — write what ONE listing's photos answer into the six fields, under the ladder, the
    currency rule, the human lock and the Human's rules D4–D6, D19.

    ``rollup`` is ``answers.aggregate`` of the listing's newest readings (with ``engine`` / ``model`` /
    ``engine_version`` / ``read_at`` = the newest reading's time, and ``mv_ids`` = {media_id:
    media_vision id}); ``None`` re-applies the stored record at $0 (after a verdict, or after G18 has
    re-read the description).

    Per field: a hand-set value is never touched (a disagreeing answer becomes a suggestion, I7). A
    value the photos hold is refreshed while the photos still say it, else retracted — the flat
    ``supersedes`` value comes back (never a description reading: the description is re-read instead,
    so a quote it no longer contains is never cited), else unknown. A HELD answer (D4 absence, D5 deal-breaker, light,
    D19: an elevator when the floor is unknown or at the high walk-up limit — the Preferences setting,
    never above 5) never reaches the field; it waits in
    the record for approval. A FILL: an unknown field takes it, unless the description says otherwise
    (D6 — the field stays unknown and a dispute opens); the same value elsewhere is corroboration; a
    value the description holds that disagrees goes UNKNOWN with a dispute (D6, neither side
    approved); laundry in-unit upgrades a building-level value from the amenity list or the text
    (the old one kept under ``supersedes``); a stronger source (a page field, an amenity slug, a value
    recorded at intake) keeps its value and the disagreement is shown. A rejected answer is not used;
    a proposal whose state is neither ``fill`` nor ``hold`` is not used either (fail closed).

    ``settle``: on the fields this pass touched, G18 re-decides its reading at $0 (``only``) and the
    record is re-applied once, so the two writers settle in ONE call — a field the photos let go of
    goes back to what the description states, and G18's statuses and conflicts follow.

    Never commits; writes nothing when nothing changes; ``log`` appends ONE ``photo_evidence``
    decision_log entry when a field changed, a dispute opened or closed, or an answer was newly held.
    Returns ``{listing_id, changes: {field: [prior, new, how, reason]}, conflicts_new, conflicts_closed,
    held_new, wrote, refilled}`` (``refilled``: the description's re-read, by field)."""
    report = {"listing_id": listing_id, "changes": {}, "conflicts_new": [], "conflicts_closed": [],
              "held_new": [], "wrote": False, "refilled": {}}
    row = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
    if row is None:
        return report
    attrs = _load_attrs(row["attributes"])
    if attrs is None:
        return report                         # an unreadable bag is never rewritten
    old = _pe.record(attrs)
    now = when or utcnow_iso()
    if rollup is None:
        if not old:
            return report
        rec = {k: old[k] for k in _PHOTO_READ_KEYS if k in old}
        props = _pe.proposals(attrs)
        disagree = {k: v for k, v in (old.get("disagree") or {}).items() if k in _pe.FIELDS} \
            if isinstance(old.get("disagree"), dict) else {}
    else:
        mv = {int(k): int(v) for k, v in (mv_ids or {}).items()}
        props = {}
        for t, p in (rollup.get("proposals") or {}).items():
            if t in _pe.FIELDS and isinstance(p, dict):
                props[t] = {**p, "media_vision_ids": [mv[m] for m in p.get("media_ids") or [] if m in mv]}
        disagree = {t: dict(c) for t, c in (rollup.get("conflicts") or {}).items()
                    if t in _pe.FIELDS and isinstance(c, dict)}
        rec = {"engine": engine, "model": model, "engine_version": engine_version,
               "read_at": read_at or now, "photos": rollup.get("photos"), "light": rollup.get("light")}
    rejected = _pe.rejected(attrs)
    old_status = _pe.status(attrs)
    old_props = _pe.proposals(attrs)
    old_conf = {_photo_conflict_key(c): c for c in _pe.conflicts(attrs)}
    floor = row["floor"] if "floor" in row.keys() else None
    limit = _walkup_limit(conn)

    new_attrs = dict(attrs)
    derived = dict(attrs["derived"]) if isinstance(attrs.get("derived"), dict) else {}
    col_sets, changes, st, against, confl = {}, {}, {}, {}, []
    superseded = [e for e in (old.get("superseded") or []) if isinstance(e, dict)]
    ne_out = None                             # G18's facts panel, when a status there must follow

    def text_status(t, status):
        nonlocal ne_out
        ne_ = ne_out if ne_out is not None else attrs.get("note_evidence")
        facts = ne_.get("facts") if isinstance(ne_, dict) else None
        if not isinstance(facts, dict) or not isinstance(facts.get(t), dict) or facts[t].get("status") == status:
            return
        ne_out = dict(ne_)
        ne_out["facts"] = {**facts, t: {**facts[t], "status": status}}

    def put(t, value, entry):
        if t in _ne.ATTRIBUTE_TARGETS:
            if value is None:
                new_attrs.pop(t, None)
            else:
                new_attrs[t] = value
        else:
            col_sets[t] = _UNKNOWN_COLUMN.get(t) if value is None else _column_value(t, value)
        if entry is None:
            derived.pop(t, None)
        else:
            derived[t] = entry

    def unknown(t):
        return None if t in _ne.ATTRIBUTE_TARGETS else _UNKNOWN_COLUMN.get(t)

    def restore(t, entry):
        sup = entry.get("supersedes")
        # a superseded DESCRIPTION reading is never put back as it was: the text may have changed since
        # (it would cite a quote no longer there) — the field goes unknown and ``settle`` re-reads it
        if isinstance(sup, dict) and sup.get("from") not in (PHOTO_SOURCE, TEXT_SOURCE) \
                and not is_unknown(t, sup.get("value")):
            put(t, sup["value"], dict(sup))
            return sup["value"]
        put(t, None, None)
        return unknown(t)

    def dispute(t, p, kind, kept, kept_from, quote=None, text_entry=None):
        c = {"target": t, "kind": kind, "photos": p.get("value"), "kept": kept, "kept_from": kept_from,
             "media_ids": list(p.get("media_ids") or []), "cues": list(p.get("cues") or [])}
        if quote:
            c["text_quote"] = quote
        prev = old_conf.get(_photo_conflict_key(c))
        if text_entry is not None:
            c["text_entry"] = _flat(text_entry)
        elif prev and isinstance(prev.get("text_entry"), dict):
            c["text_entry"] = prev["text_entry"]     # kept: the record stays stable pass after pass
        c["at"] = prev.get("at") if prev and prev.get("at") else now
        if prev is None:
            report["conflicts_new"].append(c)
        if kind == "text":
            text_status(t, "disputed")       # G18's panel says the reading is not used (D6)
        confl.append(c)

    for t in _pe.FIELDS:
        p = props.get(t)
        stored = _field_value(row, attrs, t)
        entry = provenance(attrs, t)
        ours = entry is not None and entry.get("from") == PHOTO_SOURCE
        if ours and not is_current(entry, stored):
            superseded.append(entry)          # the currency rule: someone changed it since
            derived.pop(t, None)
            ours, entry = False, None
        rej = rejected.get(t)
        if p is not None and rej is not None and same_value(rej.get("value"), p.get("value")):
            st[t] = "rejected"
            p = None
        state = p.get("state") if p is not None else None
        if p is not None and state not in ("fill", "hold"):
            state, p = None, None             # fail closed: an answer of unknown kind is never used
        if state == "fill" and t == "walkup_or_elevator" and p.get("value") == "elevator" \
                and _high_or_unknown_floor(floor, limit):
            state = "hold"                    # D19: it would clear the high walk-up deal-breaker
        v = p.get("value") if p is not None else None
        text_v = _text_says(attrs, t)

        if human_locked(attrs, t):
            if p is not None:
                if not same_value(stored, v):
                    record_suggestion(new_attrs, t, stored, v, PHOTO_SOURCE, now)
                st[t] = "locked"
            continue
        if ours:
            if state == "fill" and not _against(t, text_v, v):
                new = _pe.make_entry(t, p, rec, entry.get("at") or now, entry.get("supersedes"))
                if not same_value(stored, v):
                    new["at"] = now
                    put(t, v, new)
                    changes[t] = [stored, v, "photos", p.get("reason")]
                elif not _same_entry(entry, new):
                    derived[t] = new
                st[t] = "corroborated" if text_v is not None and same_value(text_v, v) else "filled"
                continue
            restored = restore(t, entry)      # the photos no longer hold it
            changes[t] = [stored, restored, "retract", entry.get("reason")]
            stored, entry = restored, derived.get(t)
        if p is None:
            continue
        if state == "hold":
            st[t] = "held"
            if not is_unknown(t, stored) and not same_value(stored, v):
                against[t] = {"value": stored, "from": (entry or {}).get("from") if is_current(entry, stored) else None}
            if old_status.get(t) != "held" or not same_value((old_props.get(t) or {}).get("value"), v):
                report["held_new"].append(t)
            continue
        if is_unknown(t, stored):
            if _against(t, text_v, v):        # D6: the description says otherwise; neither approved
                dispute(t, p, "text", text_v, _TEXT_KEPT_FROM, _text_quote(attrs, t))
                st[t] = "disputed"
                continue
            put(t, v, _pe.make_entry(t, p, rec, now))
            changes[t] = [stored, v, "photos", p.get("reason")]
            st[t] = "corroborated" if text_v is not None and same_value(text_v, v) else "filled"
            continue
        held_from = entry.get("from") if is_current(entry, stored) else None
        if same_value(stored, v):
            st[t] = "corroborated" if held_from == TEXT_SOURCE else "agrees"
        elif _compatible(t, stored, v):
            if v == "in_unit" and held_from in ("amenities", TEXT_SOURCE) and not _against(t, text_v, v):
                # the D5 twin: a washer seen in the unit is more specific than a building's laundry
                put(t, v, _pe.make_entry(t, p, rec, now, _flat(entry)))
                changes[t] = [stored, v, "photos", p.get("reason")]
                st[t] = "filled"
                if held_from == TEXT_SOURCE:
                    text_status(t, "kept")    # G18's reading is kept beside it, compatible
            else:
                st[t] = "compatible"
        elif held_from == TEXT_SOURCE:
            # D6: the photos and the description disagree and neither is approved -> unknown
            put(t, None, None)
            changes[t] = [stored, unknown(t), "dispute", p.get("reason")]
            dispute(t, p, "text", stored, _TEXT_KEPT_FROM, entry.get("quote"), entry)
            st[t] = "disputed"
        else:
            kept_from = _KEPT_FROM.get(held_from, f"from {held_from}") if held_from \
                else "recorded at intake, source not recorded"
            dispute(t, p, "kept", stored, kept_from)
            st[t] = "kept"

    new_rec = dict(rec)
    new_rec.update({"proposals": props, "disagree": disagree, "status": st, "against": against,
                    "conflicts": confl, "superseded": superseded[-SUPERSEDED_CAP:], "rejected": rejected})
    new_attrs[_pe.KEY] = new_rec
    if derived or "derived" in attrs:
        new_attrs["derived"] = derived
    if ne_out is not None:
        new_attrs["note_evidence"] = ne_out
    report["changes"] = changes
    kept_keys = {_photo_conflict_key(c) for c in confl}
    report["conflicts_closed"] = [c for k, c in old_conf.items() if k not in kept_keys]
    if col_sets or json.dumps(new_attrs, sort_keys=True, default=str) != \
            json.dumps(attrs, sort_keys=True, default=str):
        _save(conn, listing_id, col_sets, new_attrs)
        report["wrote"] = True
        if log and (changes or report["conflicts_new"] or report["conflicts_closed"] or report["held_new"]):
            _log(conn, PHOTO_EVENT, _photo_summary(listing_id, changes, report["conflicts_new"],
                                                   report["held_new"], props, report["conflicts_closed"]),
                 payload={"changes": changes, "conflicts": report["conflicts_new"],
                          "closed": report["conflicts_closed"],
                          "held": {t: props[t].get("value") for t in report["held_new"]},
                          "engine": rec.get("engine"), "model": rec.get("model"),
                          "engine_version": rec.get("engine_version"), "read_at": rec.get("read_at")},
                 listing_id=listing_id)
    # Settle: on every field this pass TOUCHED (a value moved, a status or a dispute changed) G18
    # re-decides its own reading at $0, against the new state — a field the photos let go of goes back
    # to what the description states (D6 needs a live disagreement to leave it unknown), and G18's
    # statuses and its own conflicts (e.g. the text against an amenity value) follow. Only those
    # fields: an unrelated verdict never re-reads the rest of the description. Then this record is
    # re-applied once (statuses follow), never looping.
    # "Touched" = the field's value moved, or a dispute with the description opened or closed. A bare
    # status change (an answer newly held, or rejected while it was held) moves nothing, so it never
    # re-reads the description — after the G18 rollback tool that would bring a retracted value back.
    old_sig = _conflict_sig(c for c in old_conf.values() if c.get("kind") == "text")
    new_sig = _conflict_sig(c for c in confl if c.get("kind") == "text")
    touched = {t for t in _pe.FIELDS if t in changes or old_sig.get(t) != new_sig.get(t)}
    if settle and touched:
        # the amenity list first (a value the photos were shadowing comes back), then the description
        derived_now = apply_derived_signals(conn, listing_id)
        note = apply_note_evidence(conn, listing_id, log=log, photos=False, only=touched) \
            if _text_facts(new_attrs) & touched else {"changes": {}, "wrote": False}
        if not derived_now and not note.get("wrote"):
            return report                     # nothing else moved: the record above is settled
        if derived_now and log:
            _log(conn, NOTE_EVENT,
                 f"Listing {listing_id}: "
                 + ", ".join(_ne.TARGET_LABELS.get(t, t.replace("_", " ")) for t in derived_now)
                 + " filled from the amenity list / station rows after the photos let go of a field.",
                 payload={"derived": list(derived_now), "after": "photo_evidence"}, listing_id=listing_id)
        again = apply_photo_evidence(conn, listing_id, None, when=now, log=log, settle=False)
        report["refilled"] = dict(note.get("changes") or {})
        report["derived"] = list(derived_now)
        report["text"] = note
        report["wrote"] = bool(report["wrote"] or derived_now or note.get("wrote") or again["wrote"])
        for k in ("changes",):
            for t, c in again[k].items():
                report[k].setdefault(t, c)
    return report


def _conflict_sig(conflicts) -> dict:
    out = {}
    for c in conflicts:
        out.setdefault(c.get("target"), []).append(json.dumps(_photo_conflict_key(c), default=str))
    return {t: sorted(v) for t, v in out.items()}


def _text_facts(attrs) -> set:
    """The photo fields G18 holds a reading for (any outcome)."""
    ne_ = attrs.get("note_evidence") if isinstance(attrs, dict) else None
    facts = ne_.get("facts") if isinstance(ne_, dict) else None
    return {t for t in _pe.FIELDS if isinstance(facts, dict) and isinstance(facts.get(t), dict)}


def _photo_summary(listing_id, changes, conflicts_new, held_new, props, closed=()) -> str:
    def name(t):
        return _ne.TARGET_LABELS.get(t, t.replace("_", " "))
    parts = [f"{name(t)} {_ne.show_value(p, t)} → {_ne.show_value(n, t)}"
             for t, (p, n, *_rest) in sorted(changes.items())]
    text = f"Listing {listing_id}: " + ("; ".join(parts) if parts else "no field changed")
    if held_new:
        text += "; held for approval: " + ", ".join(
            f"{name(t)} ({_ne.show_value(props[t].get('value'), t)})" for t in held_new)
    if conflicts_new:
        text += f"; {len(conflicts_new)} disagreement(s) shown (" + ", ".join(
            sorted({name(c['target']) for c in conflicts_new})) + ")"
    if closed:
        text += f"; {len(closed)} disagreement(s) closed (" + ", ".join(
            sorted({name(c['target']) for c in closed})) + ")"
    return (text + " (read from the listing's photos).")[:500]


def _photo_answer(conn, listing_id, target, seen):
    """(row, attrs, proposal) for a verdict on the photos' answer about ``target``; raises."""
    if target not in _pe.FIELDS:
        raise CorrectionError("not a field the photos answer")
    row = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
    if row is None:
        raise CorrectionError("no such listing")
    attrs = _load_attrs(row["attributes"])
    if attrs is None:
        raise CorrectionError("this listing's stored data could not be read")
    p = _pe.proposals(attrs).get(target)
    if p is None:
        raise CorrectionError("the photos give no answer about this")
    if seen is not None and seen != reading_token(p.get("value")):
        raise CorrectionError("the reading changed since the page was loaded")
    if human_locked(attrs, target):
        raise CorrectionError("already set by hand; Undo that first")
    return row, attrs, p


def confirm_photo_answer(conn, listing_id, target, seen=None, *, when=None) -> dict:
    """D20 — approving a photo answer IS a person confirming it by hand, the same as G18's Approve:
    the value goes into its real field with ``attributes.derived[target] = {from: 'human', value,
    verdict: 'confirm', via: 'photos', photos: {...}, prior, at}``; every writer then leaves it alone
    and ``undo_fact_correction`` restores the prior value, its source, the description's conflicts
    and the photo record's status and disputes. Works on a held, filled, disputed or kept answer;
    refused on a rejected one (undo the rejection first). ``seen`` = ``reading_token`` of the value
    the page showed. One ``correction`` entry. Never commits. Raises ``CorrectionError``."""
    row, attrs, p = _photo_answer(conn, listing_id, target, seen)
    if _pe.status(attrs).get(target) == "rejected":
        raise CorrectionError("you rejected this answer; undo the rejection first")
    new = p.get("value")
    stored = _field_value(row, attrs, target)
    now = when or utcnow_iso()
    attrs_out = dict(attrs)
    derived = dict(attrs["derived"]) if isinstance(attrs.get("derived"), dict) else {}
    ne_ = dict(attrs["note_evidence"]) if isinstance(attrs.get("note_evidence"), dict) else {}
    conflicts = [c for c in (ne_.get("conflicts") or []) if isinstance(c, dict)]
    facts = dict(ne_["facts"]) if isinstance(ne_.get("facts"), dict) else {}
    closed = [c for c in conflicts if c.get("target") == target]
    photo_prior = _pe.close_for_hand(attrs_out, target)
    rec = _pe.record(attrs)
    derived[target] = {
        "from": HUMAN_SOURCE, "value": new, "verdict": "confirm", "via": PHOTO_SOURCE,
        "photos": {**{k: p.get(k) for k in ("reason", "media_ids", "media_vision_ids", "cues")},
                   "engine": rec.get("engine"), "model": rec.get("model")},
        "prior": {"value": stored, "entry": provenance(attrs, target), "conflicts": closed,
                  "fact_status": facts[target].get("status") if isinstance(facts.get(target), dict) else None,
                  "photo": photo_prior},
        "at": now}
    col_sets = {}
    _write_field(attrs_out, col_sets, target, new)
    attrs_out["derived"] = derived
    if ne_:
        if closed:
            ne_["conflicts"] = [c for c in conflicts if c.get("target") != target]
        if isinstance(facts.get(target), dict):
            facts[target] = {**facts[target], "status": "locked"}
            ne_["facts"] = facts
        attrs_out["note_evidence"] = ne_
    _save(conn, listing_id, col_sets, attrs_out)
    label = _ne.TARGET_LABELS.get(target, target)
    _log(conn, CORRECTION_EVENT,
         f"Listing {listing_id}: {label} set by hand to {_ne.show_value(new, target)} (approved the "
         f"photos' answer); it was {_ne.show_value(stored, target)}"
         + (f"; {len(closed)} disagreement(s) with the description closed" if closed else "") + ".",
         payload={"target": target, "verdict": "confirm", "via": PHOTO_SOURCE, "value": new, "prior": stored,
                  "reading": new, "media_ids": p.get("media_ids"), "media_vision_ids": p.get("media_vision_ids"),
                  "closed_conflicts": closed, "closed_photo": photo_prior, "paired": None, "at": now},
         listing_id=listing_id)
    return {"listing_id": listing_id, "target": target, "verdict": "confirm", "value": new,
            "prior": stored, "closed": len(closed), "at": now}


def reject_photo_answer(conn, listing_id, target, seen=None, *, when=None) -> dict:
    """The Human says the photos' answer about ``target`` is wrong: it is recorded under
    ``photo_evidence.rejected`` and never used — a value the photos hold is retracted (the
    ``supersedes`` value, else unknown), a held answer is dropped, a dispute closes (the
    description's reading then fills the field again). A rejection says "not this answer", never
    the opposite value. One ``photo_evidence`` entry. Never commits. Raises ``CorrectionError``."""
    row, attrs, p = _photo_answer(conn, listing_id, target, seen)
    now = when or utcnow_iso()
    was = _pe.status(attrs).get(target)
    if was == "rejected":
        raise CorrectionError("already rejected")
    attrs_out = dict(attrs)
    rec = dict(_pe.record(attrs))
    rej = dict(_pe.rejected(attrs))
    rej[target] = {"value": p.get("value"), "media_ids": list(p.get("media_ids") or []), "at": now}
    rec["rejected"] = rej
    attrs_out[_pe.KEY] = rec
    _save(conn, listing_id, {}, attrs_out)
    rep = apply_photo_evidence(conn, listing_id, None, when=now, log=False)   # settles: the description
    after = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
    now_value = _field_value(after, _load_attrs(after["attributes"]) or {}, target)
    stored = _field_value(row, attrs, target)
    label = _ne.TARGET_LABELS.get(target, target)
    _log(conn, PHOTO_EVENT,
         f"Listing {listing_id}: rejected the photos' answer about {label} "
         f"({_ne.show_value(p.get('value'), target)})"
         + (f"; {label} {_ne.show_value(stored, target)} → {_ne.show_value(now_value, target)}"
            if not same_value(stored, now_value) and not (is_unknown(target, stored) and is_unknown(target, now_value))
            else "; no field changed") + ".",
         payload={"target": target, "verdict": "reject", "value": p.get("value"), "was": was,
                  "media_ids": p.get("media_ids"), "media_vision_ids": p.get("media_vision_ids"),
                  "prior": stored, "now": now_value, "changes": rep["changes"],
                  "refilled": rep.get("refilled"), "at": now},
         listing_id=listing_id)
    return {"listing_id": listing_id, "target": target, "verdict": "reject", "value": p.get("value"),
            "prior": stored, "now": now_value, "at": now}


def unreject_photo_answer(conn, listing_id, target, at, *, when=None) -> dict:
    """Undo a rejection (a compare-and-swap on its ``at``): the answer is used again, re-applied at
    $0 under the same rules. Returns ``{ok, reason, listing_id, target}``. Never commits."""
    out = {"ok": False, "reason": UNDO_REFUSED, "listing_id": listing_id, "target": target}
    if target not in _pe.FIELDS:
        return out
    row = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
    attrs = _load_attrs(row["attributes"]) if row is not None else None
    if attrs is None:
        return out
    rej = dict(_pe.rejected(attrs))
    mine = rej.get(target)
    if not isinstance(mine, dict) or not at or mine.get("at") != at:
        return out
    now = when or utcnow_iso()
    rej.pop(target)
    attrs_out = dict(attrs)
    rec = dict(_pe.record(attrs))
    rec["rejected"] = rej
    attrs_out[_pe.KEY] = rec
    _save(conn, listing_id, {}, attrs_out)
    rep = apply_photo_evidence(conn, listing_id, None, when=now, log=False)
    after = conn.execute("SELECT attributes FROM listings WHERE id = ?", (listing_id,)).fetchone()
    status = _pe.status(_load_attrs(after["attributes"]) or {}).get(target) if after is not None else None
    label = _ne.TARGET_LABELS.get(target, target)
    _log(conn, PHOTO_EVENT,
         f"Listing {listing_id}: undid the rejection of the photos' answer about {label} "
         f"({_ne.show_value(mine.get('value'), target)}); it is considered again: "
         f"{_UNREJECT_WORDS.get(status, 'the photos give no answer now')}.",
         payload={"target": target, "verdict": "clear", "undo_of": at, "value": mine.get("value"),
                  "status": status, "changes": rep["changes"], "at": now},
         listing_id=listing_id)
    out.update(ok=True, reason=None, status=status)
    return out


_UNREJECT_WORDS = {"filled": "used", "corroborated": "used (it matches the description)",
                   "agrees": "it matches the value already held", "compatible": "compatible with the value held",
                   "held": "waiting for approval, not used yet",
                   "disputed": "it disagrees with the description; the field is unknown until one side is approved",
                   "kept": "another source is kept", "locked": "the field is set by hand"}
