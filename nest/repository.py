"""Data-layer boundary.

Everything above this module works with dataclasses from ``models``; everything
below is SQLite. All JSON (de)serialization for the flexible columns lives here,
so no other layer has to know how storage is shaped.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Optional

from . import db
from .normalize import se_listing_id
from .models import (
    DecisionLog,
    FeedbackEvent,
    Listing,
    Preference,
    Score,
    Suggestion,
)


# ---------------------------------------------------------------------------
# Row <-> model mapping
# ---------------------------------------------------------------------------
def _b(value) -> bool:
    return bool(value)


def _ob(value):
    """Optional bool: SQL NULL -> None (unknown), otherwise a real bool. Used for the
    tri-state fee / stabilization columns so 'unknown' never collapses to False."""
    return None if value is None else bool(value)


def _ib(value):
    """Optional bool/int -> value for storage; None stays NULL (unknown)."""
    return None if value is None else int(value)


def _listing_from_row(r: sqlite3.Row) -> Listing:
    return Listing(
        id=r["id"],
        title=r["title"],
        address=r["address"],
        neighborhood=r["neighborhood"],
        unit_type=r["unit_type"],
        bedrooms=r["bedrooms"],
        sqft=r["sqft"],
        rent=r["rent"],
        is_no_fee=_ob(r["is_no_fee"]),
        tenant_broker_fee=r["tenant_broker_fee"],
        tenant_hired_broker=_ob(r["tenant_hired_broker"]),
        is_rent_stabilized=_ob(r["is_rent_stabilized"]),
        floor=r["floor"],
        walkup_or_elevator=r["walkup_or_elevator"],
        laundry=r["laundry"],
        nearest_subway=r["nearest_subway"],
        subway_lines=r["subway_lines"],
        security_deposit=r["security_deposit"],
        application_fee=r["application_fee"],
        utilities_included=r["utilities_included"],
        lease_length_months=r["lease_length_months"],
        source=r["source"],
        url=r["url"],
        notes=r["notes"],
        attributes=json.loads(r["attributes"] or "{}"),
        status=r["status"],
        created_at=r["created_at"],
    )


def _preference_from_row(r: sqlite3.Row) -> Preference:
    return Preference(
        id=r["id"],
        key=r["key"],
        label=r["label"],
        tier=r["tier"],
        weight=r["weight"],
        params=json.loads(r["params"] or "{}"),
        active=_b(r["active"]),
        rationale=r["rationale"],
        created_at=r["created_at"],
        updated_at=r["updated_at"],
    )


def _score_from_row(r: sqlite3.Row) -> Score:
    return Score(
        id=r["id"],
        listing_id=r["listing_id"],
        total=r["total"],
        blocked=_b(r["blocked"]),
        breakdown=json.loads(r["breakdown"] or "[]"),
        flags=json.loads(r["flags"] or "[]"),
        metrics=json.loads(r["metrics"] or "{}"),
        engine_version=r["engine_version"],
        created_at=r["created_at"],
    )


def _feedback_from_row(r: sqlite3.Row) -> FeedbackEvent:
    return FeedbackEvent(
        id=r["id"],
        listing_id=r["listing_id"],
        kind=r["kind"],
        reason=r["reason"],
        created_at=r["created_at"],
    )


def _suggestion_from_row(r: sqlite3.Row) -> Suggestion:
    return Suggestion(
        id=r["id"],
        body=r["body"],
        kind=r["kind"],
        payload=json.loads(r["payload"] or "{}"),
        context=json.loads(r["context"] or "{}"),
        status=r["status"],
        reply=r["reply"],
        replied_at=r["replied_at"],
        created_at=r["created_at"],
    )


class Repository:
    """Thin CRUD over the SQLite database. One instance per request is fine."""

    # -- lifecycle ----------------------------------------------------------
    def __init__(self) -> None:
        db.init_db()

    def _conn(self) -> sqlite3.Connection:
        return db.connect()

    # -- listings -----------------------------------------------------------
    def add_listing(self, listing: Listing) -> int:
        conn = self._conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO listings (
                    title, address, neighborhood, unit_type, bedrooms, sqft, rent,
                    is_no_fee, tenant_broker_fee, tenant_hired_broker, is_rent_stabilized,
                    floor, walkup_or_elevator, laundry, nearest_subway, subway_lines,
                    security_deposit, application_fee, utilities_included, lease_length_months,
                    source, url, notes, attributes, status, created_at,
                    first_seen_at, last_seen_at, se_listing_id
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    listing.title, listing.address, listing.neighborhood, listing.unit_type,
                    listing.bedrooms, listing.sqft, listing.rent,
                    _ib(listing.is_no_fee), listing.tenant_broker_fee,
                    _ib(listing.tenant_hired_broker), _ib(listing.is_rent_stabilized),
                    listing.floor, listing.walkup_or_elevator, listing.laundry,
                    listing.nearest_subway, listing.subway_lines, listing.security_deposit,
                    listing.application_fee, listing.utilities_included, listing.lease_length_months,
                    listing.source, listing.url, listing.notes,
                    json.dumps(listing.attributes), listing.status, listing.created_at,
                    # G16: every row is seen when it is stored; the ad's StreetEasy ID rides along.
                    listing.created_at, listing.created_at,
                    se_listing_id(listing.url, listing.attributes),
                ),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def get_listing(self, listing_id: int) -> Optional[Listing]:
        conn = self._conn()
        try:
            r = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
            return _listing_from_row(r) if r else None
        finally:
            conn.close()

    def gallery_photos(self, listing_ids, per_limit=None) -> dict:
        """{listing_id: [{'media_id','source_url','local_path'} …]} for variant='gallery',
        ordered by position (nulls last). ``per_limit`` caps photos per listing (None = all).
        Hydrates the list/detail/map carousels (gen9.1). Carries ``media_id`` (G14) so a card /
        detail photo can join its per-image vision (``media_vision`` is keyed by media_id)."""
        ids = [int(i) for i in listing_ids if i is not None]
        if not ids:
            return {}
        conn = self._conn()
        try:
            ph = ",".join("?" for _ in ids)
            rows = conn.execute(
                "SELECT id AS media_id, listing_id, source_url, local_path FROM listing_media "
                "WHERE variant='gallery' AND listing_id IN (%s) "
                "ORDER BY listing_id, position IS NULL, position, id" % ph,
                tuple(ids),
            ).fetchall()
        finally:
            conn.close()
        out: dict = {}
        for row in rows:
            bucket = out.setdefault(row["listing_id"], [])
            if per_limit is None or len(bucket) < per_limit:
                bucket.append({"media_id": row["media_id"], "source_url": row["source_url"],
                               "local_path": row["local_path"]})
        return out

    def get_listing_by_url(self, url: str) -> Optional[Listing]:
        """The earliest listing stored under this exact url, or None. Used to
        dedupe/enrich captures (a detail capture finds the search-created stub)."""
        if not url:
            return None
        conn = self._conn()
        try:
            r = conn.execute(
                "SELECT * FROM listings WHERE url = ? ORDER BY id LIMIT 1", (url,)
            ).fetchone()
            return _listing_from_row(r) if r else None
        finally:
            conn.close()

    def get_listing_by_se_id(self, se_id: str) -> Optional[Listing]:
        """G16: the earliest listing carrying this StreetEasy listing ID, or None. One ID
        is one advertisement, whatever URL shape it was captured under."""
        if not se_id:
            return None
        conn = self._conn()
        try:
            r = conn.execute(
                "SELECT * FROM listings WHERE se_listing_id = ? ORDER BY id LIMIT 1", (str(se_id),)
            ).fetchone()
            return _listing_from_row(r) if r else None
        finally:
            conn.close()

    def list_observations(self, listing_ids) -> dict:
        """G16: ``{listing_id: [observation, ...]}`` newest first — each a dict with
        ``captured_at``, ``page_kind``, ``rent`` and the decoded ``fields``."""
        ids = [int(i) for i in listing_ids if i is not None]
        if not ids:
            return {}
        conn = self._conn()
        try:
            ph = ",".join("?" for _ in ids)
            rows = conn.execute(
                "SELECT listing_id, captured_at, page_kind, rent, fields_json FROM listing_observations "
                f"WHERE listing_id IN ({ph}) ORDER BY captured_at DESC, id DESC", tuple(ids)).fetchall()
        finally:
            conn.close()
        out: dict = {}
        for r in rows:
            try:
                fields = json.loads(r["fields_json"] or "{}")
            except (TypeError, ValueError):
                fields = {}
            out.setdefault(r["listing_id"], []).append({
                "captured_at": r["captured_at"], "page_kind": r["page_kind"],
                "rent": r["rent"], "fields": fields if isinstance(fields, dict) else {}})
        return out

    def identity_facts(self, listing_ids=None) -> dict:
        """G16: the per-listing identity facts the dedup ladder reads, in one query —
        ``{id: {unit_id, building_id, unit_number, provisional, se_id, first_seen, last_seen}}``."""
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT l.id, l.unit_id, l.se_listing_id, l.first_seen_at, l.last_seen_at, "
                "u.building_id, u.unit_number, u.provisional FROM listings l "
                "LEFT JOIN units u ON u.id = l.unit_id").fetchall()
        finally:
            conn.close()
        want = None if listing_ids is None else {int(i) for i in listing_ids}
        out = {}
        for r in rows:
            if want is not None and r["id"] not in want:
                continue
            out[r["id"]] = {"unit_id": r["unit_id"], "building_id": r["building_id"],
                            "unit_number": r["unit_number"], "provisional": bool(r["provisional"]),
                            "se_id": r["se_listing_id"], "first_seen": r["first_seen_at"],
                            "last_seen": r["last_seen_at"]}
        return out

    def update_listing(self, listing: Listing, write_status: bool = True) -> None:
        """Overwrite a stored listing's columns by id (used to persist an
        enrichment merge). Tri-state fee columns store NULL for unknown.

        ``write_status=False`` leaves the status column alone: an enrichment write holds a copy
        read earlier, and must not undo a status that changed meanwhile (her like, a tidy move)."""
        conn = self._conn()
        try:
            conn.execute(
                """
                UPDATE listings SET
                    title=?, address=?, neighborhood=?, unit_type=?, bedrooms=?, sqft=?, rent=?,
                    is_no_fee=?, tenant_broker_fee=?, tenant_hired_broker=?, is_rent_stabilized=?,
                    floor=?, walkup_or_elevator=?, laundry=?, nearest_subway=?, subway_lines=?,
                    security_deposit=?, application_fee=?, utilities_included=?, lease_length_months=?,
                    source=?, url=?, notes=?, attributes=?, status=COALESCE(?, status)
                WHERE id=?
                """,
                (
                    listing.title, listing.address, listing.neighborhood, listing.unit_type,
                    listing.bedrooms, listing.sqft, listing.rent,
                    _ib(listing.is_no_fee), listing.tenant_broker_fee,
                    _ib(listing.tenant_hired_broker), _ib(listing.is_rent_stabilized),
                    listing.floor, listing.walkup_or_elevator, listing.laundry,
                    listing.nearest_subway, listing.subway_lines, listing.security_deposit,
                    listing.application_fee, listing.utilities_included, listing.lease_length_months,
                    listing.source, listing.url, listing.notes,
                    json.dumps(listing.attributes), listing.status if write_status else None, listing.id,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def list_listings(self, statuses: Optional[list] = None) -> list:
        conn = self._conn()
        try:
            if statuses:
                placeholders = ",".join("?" for _ in statuses)
                rows = conn.execute(
                    f"SELECT * FROM listings WHERE status IN ({placeholders}) ORDER BY created_at DESC",
                    tuple(statuses),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM listings ORDER BY created_at DESC").fetchall()
            return [_listing_from_row(r) for r in rows]
        finally:
            conn.close()

    def query_listings(self, statuses=None, price_min=None, price_max=None,
                       beds_min=None, beds_max=None, area=None,
                       q=None, no_fee=None, neighborhoods=None,
                       verified_only=None, rent_stabilized_only=None, max_deposit=None) -> list:
        """List listings with optional price / bedroom / neighborhood / text filters.
        Pure SQL over stored listings — never touches the network.

        ``q`` is a free-text substring matched over address + neighborhood + notes +
        the attributes bag (so a broker or property-type in ``attributes`` is
        searchable). ``neighborhoods`` is an exact-match set (from the facet
        checkboxes); ``area`` remains a free-text neighborhood LIKE for older links."""
        clauses, args = [], []
        if statuses:
            clauses.append("status IN (%s)" % ",".join("?" for _ in statuses))
            args += list(statuses)
        if price_min is not None:
            clauses.append("rent >= ?"); args.append(float(price_min))
        if price_max is not None:
            clauses.append("rent <= ?"); args.append(float(price_max))
        if beds_min is not None:
            clauses.append("bedrooms >= ?"); args.append(float(beds_min))
        if beds_max is not None:
            clauses.append("bedrooms <= ?"); args.append(float(beds_max))
        if area:
            clauses.append("LOWER(neighborhood) LIKE ?")
            args.append("%" + str(area).strip().lower() + "%")
        hoods = [h for h in (neighborhoods or []) if h]
        if hoods:
            clauses.append("neighborhood IN (%s)" % ",".join("?" for _ in hoods))
            args += hoods
        if no_fee is True:
            clauses.append("is_no_fee = 1")
        if verified_only:                              # decisive fee status is KNOWN (not a stub)
            clauses.append("is_no_fee IS NOT NULL")
        if rent_stabilized_only:                       # tri-state: NULL/unknown AND False both excluded
            clauses.append("is_rent_stabilized = 1")
        if max_deposit is not None:                    # an unknown deposit never silently passes (I2)
            clauses.append("security_deposit IS NOT NULL AND security_deposit <= ?")
            args.append(float(max_deposit))
        if q and str(q).strip():
            # Escape LIKE metacharacters so a literal % / _ in the box is not a wildcard.
            s = str(q).strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = f"%{s}%"
            clauses.append(
                "(LOWER(address) LIKE ? ESCAPE '\\' OR LOWER(neighborhood) LIKE ? ESCAPE '\\' "
                "OR LOWER(notes) LIKE ? ESCAPE '\\' OR LOWER(attributes) LIKE ? ESCAPE '\\')"
            )
            args += [like, like, like, like]
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        conn = self._conn()
        try:
            rows = conn.execute(
                f"SELECT * FROM listings{where} ORDER BY created_at DESC", tuple(args)
            ).fetchall()
            return [_listing_from_row(r) for r in rows]
        finally:
            conn.close()

    def list_listings_after(self, since_id: int = 0, limit: int = 500) -> list:
        """G6.1 T3 sync export: listings with id > ``since_id``, oldest-id first, capped.
        The monotonic id is the export cursor — a local pull advances past the highest
        id it has seen so a re-pull never re-fetches (idempotent, append-only)."""
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT * FROM listings WHERE id > ? ORDER BY id ASC LIMIT ?",
                (int(since_id), int(limit)),
            ).fetchall()
            return [_listing_from_row(r) for r in rows]
        finally:
            conn.close()

    def facets(self, statuses: Optional[list] = None) -> dict:
        """Aggregate counts for the sidebar filter bar, scoped to ``statuses``.

        Returns neighborhoods [{name, count}] (desc by count), the price range
        {min, max}, and bedroom buckets [{n, count}]. Pure SQL, active-scope aware."""
        where, args = "", []
        if statuses:
            where = " WHERE status IN (%s)" % ",".join("?" for _ in statuses)
            args = list(statuses)
        conn = self._conn()
        try:
            hoods = conn.execute(
                f"SELECT neighborhood AS name, COUNT(*) AS c FROM listings{where}"
                f"{' AND' if where else ' WHERE'} neighborhood <> '' "
                "GROUP BY neighborhood ORDER BY c DESC, name ASC",
                tuple(args),
            ).fetchall()
            pr = conn.execute(
                f"SELECT MIN(rent) AS mn, MAX(rent) AS mx FROM listings{where}"
                f"{' AND' if where else ' WHERE'} rent > 0",
                tuple(args),
            ).fetchone()
            beds = conn.execute(
                f"SELECT CAST(bedrooms AS INT) AS n, COUNT(*) AS c FROM listings{where} "
                "GROUP BY CAST(bedrooms AS INT) ORDER BY n ASC",
                tuple(args),
            ).fetchall()
            return {
                "neighborhoods": [{"name": r["name"], "count": r["c"]} for r in hoods],
                "price": {"min": pr["mn"], "max": pr["mx"]},
                "beds": [{"n": r["n"], "count": r["c"]} for r in beds],
            }
        finally:
            conn.close()

    def set_listing_status(self, listing_id: int, status: str) -> None:
        conn = self._conn()
        try:
            conn.execute("UPDATE listings SET status = ? WHERE id = ?", (status, listing_id))
            conn.commit()
        finally:
            conn.close()

    # -- preferences --------------------------------------------------------
    def list_preferences(self, active_only: bool = False) -> list:
        conn = self._conn()
        try:
            sql = "SELECT * FROM preferences"
            if active_only:
                sql += " WHERE active = 1"
            sql += " ORDER BY tier, id"
            return [_preference_from_row(r) for r in conn.execute(sql).fetchall()]
        finally:
            conn.close()

    def get_preference(self, pref_id: int) -> Optional[Preference]:
        conn = self._conn()
        try:
            r = conn.execute("SELECT * FROM preferences WHERE id = ?", (pref_id,)).fetchone()
            return _preference_from_row(r) if r else None
        finally:
            conn.close()

    def upsert_preference(self, pref: Preference) -> int:
        """Insert a preference or update it by its unique ``key``."""
        from .models import utcnow_iso

        conn = self._conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO preferences (key, label, tier, weight, params, active, rationale, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(key) DO UPDATE SET
                    label=excluded.label, tier=excluded.tier, weight=excluded.weight,
                    params=excluded.params, active=excluded.active, rationale=excluded.rationale,
                    updated_at=excluded.updated_at
                """,
                (
                    pref.key, pref.label, pref.tier, pref.weight, json.dumps(pref.params),
                    int(pref.active), pref.rationale, pref.created_at, utcnow_iso(),
                ),
            )
            conn.commit()
            if cur.lastrowid:
                return int(cur.lastrowid)
            row = conn.execute("SELECT id FROM preferences WHERE key = ?", (pref.key,)).fetchone()
            return int(row["id"])
        finally:
            conn.close()

    def update_preference_fields(self, pref_id: int, *, weight=None, active=None) -> None:
        from .models import utcnow_iso

        conn = self._conn()
        try:
            sets, args = [], []
            if weight is not None:
                sets.append("weight = ?")
                args.append(weight)
            if active is not None:
                sets.append("active = ?")
                args.append(int(active))
            if not sets:
                return
            sets.append("updated_at = ?")
            args.append(utcnow_iso())
            args.append(pref_id)
            conn.execute(f"UPDATE preferences SET {', '.join(sets)} WHERE id = ?", tuple(args))
            conn.commit()
        finally:
            conn.close()

    # -- feedback -----------------------------------------------------------
    def add_feedback(self, event: FeedbackEvent) -> int:
        conn = self._conn()
        try:
            cur = conn.execute(
                "INSERT INTO feedback_events (listing_id, kind, reason, created_at) VALUES (?,?,?,?)",
                (event.listing_id, event.kind, event.reason, event.created_at),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def list_feedback(self, listing_id: int) -> list:
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT * FROM feedback_events WHERE listing_id = ? ORDER BY created_at DESC",
                (listing_id,),
            ).fetchall()
            return [_feedback_from_row(r) for r in rows]
        finally:
            conn.close()

    def latest_reject_reason(self, listing_id: int) -> Optional[str]:
        conn = self._conn()
        try:
            r = conn.execute(
                "SELECT reason FROM feedback_events WHERE listing_id = ? AND kind = 'reject' "
                "ORDER BY created_at DESC LIMIT 1",
                (listing_id,),
            ).fetchone()
            return r["reason"] if r else None
        finally:
            conn.close()

    # -- scores -------------------------------------------------------------
    def save_score(self, score: Score) -> int:
        conn = self._conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO scores (listing_id, total, blocked, breakdown, flags, metrics, engine_version, created_at)
                VALUES (?,?,?,?,?,?,?,?)
                """,
                (
                    score.listing_id, score.total, int(score.blocked),
                    json.dumps(score.breakdown), json.dumps(score.flags),
                    json.dumps(score.metrics), score.engine_version, score.created_at,
                ),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def latest_score(self, listing_id: int) -> Optional[Score]:
        conn = self._conn()
        try:
            r = conn.execute(
                "SELECT * FROM scores WHERE listing_id = ? ORDER BY created_at DESC, id DESC LIMIT 1",
                (listing_id,),
            ).fetchone()
            return _score_from_row(r) if r else None
        finally:
            conn.close()

    # -- decision log (memory / fossils) ------------------------------------
    def log_decision(self, entry: DecisionLog) -> int:
        conn = self._conn()
        try:
            cur = conn.execute(
                "INSERT INTO decision_log (event_type, summary, listing_id, payload, created_at) VALUES (?,?,?,?,?)",
                (entry.event_type, entry.summary, entry.listing_id, json.dumps(entry.payload), entry.created_at),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def list_decisions(self, limit: int = 200) -> list:
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT * FROM decision_log ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [
                DecisionLog(
                    id=r["id"], event_type=r["event_type"], summary=r["summary"],
                    listing_id=r["listing_id"], payload=json.loads(r["payload"] or "{}"),
                    created_at=r["created_at"],
                )
                for r in rows
            ]
        finally:
            conn.close()

    # -- settings -----------------------------------------------------------
    def get_settings(self) -> dict:
        conn = self._conn()
        try:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            return {r["key"]: json.loads(r["value"]) for r in rows}
        finally:
            conn.close()

    def set_setting(self, key: str, value) -> None:
        conn = self._conn()
        try:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)),
            )
            conn.commit()
        finally:
            conn.close()

    # -- suggestions (G6) — Alyssa->maker channel; ISOLATED from feedback_events --
    def add_suggestion(self, s: Suggestion) -> int:
        conn = self._conn()
        try:
            cur = conn.execute(
                "INSERT INTO suggestions (body, kind, payload, context, status, reply, "
                "replied_at, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (s.body, s.kind, json.dumps(s.payload), json.dumps(s.context),
                 s.status, s.reply, s.replied_at, s.created_at),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def list_suggestions(self, status: Optional[str] = None) -> list:
        conn = self._conn()
        try:
            if status:
                rows = conn.execute(
                    "SELECT * FROM suggestions WHERE status = ? ORDER BY created_at DESC, id DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM suggestions ORDER BY created_at DESC, id DESC"
                ).fetchall()
            return [_suggestion_from_row(r) for r in rows]
        finally:
            conn.close()

    def get_suggestion(self, sid: int) -> Optional[Suggestion]:
        conn = self._conn()
        try:
            r = conn.execute("SELECT * FROM suggestions WHERE id = ?", (sid,)).fetchone()
            return _suggestion_from_row(r) if r else None
        finally:
            conn.close()

    def set_suggestion_status(self, sid: int, status: str) -> None:
        """Triage move: new -> read -> archived. Append-only spirit (I6): 'archived'
        is a status change, NEVER a delete — the row and her words remain."""
        conn = self._conn()
        try:
            conn.execute("UPDATE suggestions SET status = ? WHERE id = ?", (status, sid))
            conn.commit()
        finally:
            conn.close()

    def set_suggestion_reply(self, sid: int, reply: str) -> None:
        """RESERVED two-way seam — built but unused in v1 (the channel is one-way and
        the UI never surfaces a reply). Present so a future generation can upgrade
        without a schema migration."""
        from .models import utcnow_iso
        conn = self._conn()
        try:
            conn.execute(
                "UPDATE suggestions SET reply = ?, replied_at = ? WHERE id = ?",
                (reply, utcnow_iso(), sid),
            )
            conn.commit()
        finally:
            conn.close()

    def set_suggestion_payload(self, sid: int, key: str, value) -> None:
        """G7: merge one key into a suggestion's flexible payload (value None removes it).
        Used for the 'you asked -> done' loop — the maker writes payload['shipped_at'],
        Alyssa writes payload['ack_seen'] — a payload write, NEVER a delete (I6), and it
        composes with the new/read/archived status without a schema migration."""
        conn = self._conn()
        try:
            row = conn.execute("SELECT payload FROM suggestions WHERE id = ?", (sid,)).fetchone()
            if row is None:
                return
            payload = json.loads(row["payload"] or "{}")
            if value is None:
                payload.pop(key, None)
            else:
                payload[key] = value
            conn.execute("UPDATE suggestions SET payload = ? WHERE id = ?", (json.dumps(payload), sid))
            conn.commit()
        finally:
            conn.close()

    def suggestions_awaiting_ack(self) -> list:
        """Suggestions the maker marked shipped that Alyssa hasn't acknowledged yet —
        powers the quiet 'you suggested this — it's live now' ribbon."""
        return [s for s in self.list_suggestions()
                if (s.payload or {}).get("shipped_at") and not (s.payload or {}).get("ack_seen")]

    def count_suggestions(self, status: Optional[str] = None) -> int:
        conn = self._conn()
        try:
            if status:
                r = conn.execute(
                    "SELECT COUNT(*) AS c FROM suggestions WHERE status = ?", (status,)
                ).fetchone()
            else:
                r = conn.execute("SELECT COUNT(*) AS c FROM suggestions").fetchone()
            return int(r["c"])
        finally:
            conn.close()

    # -- deduplication (G4) — fold groups; listing rows are never touched --------
    def replace_dup_group(self, group_id: str, members: list) -> None:
        """Set a fold group's member links (delete + reinsert). ``members`` is a
        list of {listing_id, role, confidence, reasons}. A group already CONFIRMED
        by Alyssa keeps that status across a rescan (I7)."""
        from .models import utcnow_iso

        conn = self._conn()
        try:
            prior = conn.execute(
                "SELECT status FROM duplicate_links WHERE group_id = ? LIMIT 1", (group_id,)
            ).fetchone()
            status = "confirmed" if (prior and prior["status"] == "confirmed") else "suggested"
            conn.execute("DELETE FROM duplicate_links WHERE group_id = ?", (group_id,))
            for m in members:
                conn.execute(
                    "INSERT INTO duplicate_links (group_id, listing_id, role, confidence, status, "
                    "reasons, created_at) VALUES (?,?,?,?,?,?,?)",
                    (group_id, m["listing_id"], m.get("role", "member"),
                     m.get("confidence", "high"), status, json.dumps(m.get("reasons", [])),
                     utcnow_iso()),
                )
            conn.commit()
        finally:
            conn.close()

    def clear_all_dup_links(self) -> None:
        conn = self._conn()
        try:
            conn.execute("DELETE FROM duplicate_links")
            conn.commit()
        finally:
            conn.close()

    def list_dup_links(self) -> list:
        conn = self._conn()
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM duplicate_links").fetchall()]
        finally:
            conn.close()

    def confirm_dup_group(self, group_id: str) -> None:
        conn = self._conn()
        try:
            conn.execute("UPDATE duplicate_links SET status = 'confirmed' WHERE group_id = ?", (group_id,))
            conn.commit()
        finally:
            conn.close()

    def delete_dup_group(self, group_id: str) -> None:
        conn = self._conn()
        try:
            conn.execute("DELETE FROM duplicate_links WHERE group_id = ?", (group_id,))
            conn.commit()
        finally:
            conn.close()

    def dismissed_pairs(self) -> set:
        """Pairs Alyssa dismissed as 'not the same' — read from the append-only
        decision_log so a rejected pair is never re-suggested or re-folded (I6/I7)."""
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT payload FROM decision_log WHERE event_type = 'dedup'"
            ).fetchall()
        finally:
            conn.close()
        out = set()
        for r in rows:
            try:
                p = json.loads(r["payload"] or "{}")
            except (TypeError, ValueError):
                continue
            act = p.get("action")
            if act == "dismiss" and isinstance(p.get("pair"), list) and len(p["pair"]) == 2:
                out.add(frozenset(p["pair"]))
            elif act == "split" and isinstance(p.get("members"), list):
                m = [x for x in p["members"] if isinstance(x, int)]
                for i in range(len(m)):
                    for j in range(i + 1, len(m)):
                        out.add(frozenset((m[i], m[j])))
        return out

    def confirmed_pairs(self) -> set:
        """Pairs Alyssa merged ('yes, the same') — from the append-only decision_log.
        A merged pair force-folds even at less-than-high confidence (I7)."""
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT payload FROM decision_log WHERE event_type = 'dedup'"
            ).fetchall()
        finally:
            conn.close()
        out = set()
        for r in rows:
            try:
                p = json.loads(r["payload"] or "{}")
            except (TypeError, ValueError):
                continue
            if p.get("action") == "merge" and isinstance(p.get("pair"), list) and len(p["pair"]) == 2:
                out.add(frozenset(p["pair"]))
        return out

    # -- commute cache (G5) — keyed (listing_id, anchor_key, mode) ---------------
    def get_commute(self, listing_id: int, anchor_key: str, mode: str):
        conn = self._conn()
        try:
            r = conn.execute(
                "SELECT * FROM commute_cache WHERE listing_id=? AND anchor_key=? AND mode=? "
                "ORDER BY id DESC LIMIT 1", (listing_id, anchor_key, mode),
            ).fetchone()
            return dict(r) if r else None
        finally:
            conn.close()

    def set_commute(self, listing_id, anchor_key, mode, minutes, source, summary) -> None:
        from .models import utcnow_iso
        conn = self._conn()
        try:
            conn.execute(
                "INSERT INTO commute_cache (listing_id, anchor_key, mode, minutes, source, "
                "summary, created_at) VALUES (?,?,?,?,?,?,?)",
                (listing_id, anchor_key, mode, minutes, source, summary or "", utcnow_iso()),
            )
            conn.commit()
        finally:
            conn.close()

    def count_listings(self) -> int:
        conn = self._conn()
        try:
            return int(conn.execute("SELECT COUNT(*) AS c FROM listings").fetchone()["c"])
        finally:
            conn.close()

    def count_preferences(self) -> int:
        conn = self._conn()
        try:
            return int(conn.execute("SELECT COUNT(*) AS c FROM preferences").fetchone()["c"])
        finally:
            conn.close()
