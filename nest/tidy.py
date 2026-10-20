"""Tidy: duplicate listings and listings that left the market, swept on a schedule.

The Human's decisions (2026-10-20):
- An expired listing moves to the Off market shelf (Places -> Off market). It leaves the list, the
  map, Top Picks and the duplicate review, stays readable on the shelf with its reason, and the
  maker can put it back. Nothing is deleted (I6): a move is a status change plus a decision_log row,
  and every move can be undone (I7).
- Two signals mean a listing has expired:
  1. StreetEasy's own history of the listing says it left the market (rented, no longer available,
     delisted, in contract, temporarily off the market);
  2. the apartment was listed again: a newer listing of the same apartment, and the two were never
     on the market at the same time (D8, after the review found that every automatic "replaced" on
     the live data was a cross-post: two ads of one apartment both live, which stay one folded card
     on the list and never go to the shelf).
- Strong signals act by themselves; the rest wait for the maker as proposals applied in a batch:
  * by themselves: signal 1; signal 2 when the older listing holds nothing the newer one lacks
    (no known fact, description or photos that only the older one has, no fact the two disagree on);
  * never by themselves: a listing Alyssa reacted to (liked, saved, undecided); a listing a person
    put back or kept (that holds until new evidence appears); a pair whose live times Nest cannot tell.
- The sweep runs after each Harvest run ends and once a day. It reads only this database and never
  opens StreetEasy (DATA_COLLECTION_NORTH_STAR section 6).

How the evidence is read:
- A listing's own events are the ``property_history`` rows whose ``source_listing_ref`` is its
  StreetEasy listing ID. Any detail page of the same apartment carries them, so a sibling listing's
  capture can tell Nest that this one was rented. The newest event decides; within one date the row
  Nest learned later wins, and within one capture StreetEasy's own order (newest first) does.
- A search result shows only listings on the market, so a search sighting AFTER Nest learned of the
  off-market event outweighs it: the listing is not moved, and one moved by the sweep comes back.
  Nest "learned" it when the history row was written, or later when the listing's own detail page
  was captured again and still ended on that event (the page carries its own history, and an event
  already recorded is not written twice).
- "Listed again" reads G16's live windows (``dedup.live_together``: on-market date or first sighting
  to the last sighting, or StreetEasy IDs posted together). The newer listing is the one whose window
  starts last. An older one counts as listed again only with proof that it was gone, read in search
  SESSIONS (search sightings with no gap over SESSION_GAP_S between them; one Harvest run, or one
  evening of runs): the older one was seen in a search, and a later session showed the newer one
  and not the older one. A gap between two sightings proves nothing on its own (one run can last an
  hour). Without that proof (sparse captures, the July backfill) the fold simply stays one card. When
  both carry StreetEasy IDs and the IDs disagree with the windows about which is newer, a person
  decides; when the older one asked a higher rent, a later search's price limit may have left it
  out, and a person decides too.

Every rule here is read again from the database on each run; the decision_log rows with
``event_type='tidy'`` are the authority for what a person decided (keep, restore, undo).
English-only (I8).
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Optional

from .models import utcnow_iso

log = logging.getLogger("nest")

OFF_MARKET = "off_market"
REPLACED = "replaced"
RETIRED = (OFF_MARKET, REPLACED)
ACTIVE = ("active", "liked", "saved", "undecided")
REACTED = ("liked", "saved", "undecided")
# StreetEasy history statuses that mean the listing left the market, in plain words.
OFF_EVENTS = {
    "rented": "rented",
    "no_longer_available": "no longer available",
    "delisted": "delisted",
    "in_contract": "in contract",
    "temporarily_off_market": "temporarily off the market",
}
EVENT = "tidy"                  # decision_log event_type of every row this module writes
BY_SWEEP, BY_MAKER = "sweep", "maker"
STATE_KEY = "tidy_state"        # per-database setting: {last_sweep_at, last_sweep_id, last_harvest_run}
DAILY_S = 24 * 3600
TICK_S = 60
FIRST_TICK_S = 120              # let the startup steps finish before the first look
HARVEST_QUIET_S = 15 * 60       # a run with no final report counts as over after this much quiet
SESSION_GAP_S = 6 * 3600        # search sightings further apart than this belong to two sessions
AUTO_START = True               # tests turn the scheduler off (tests/conftest.py)

# Plain names for the facts a fold card unions (dedup._UNION_FIELDS).
FIELD_LABELS = {
    "rent": "rent", "is_no_fee": "no-fee", "tenant_broker_fee": "broker fee",
    "security_deposit": "deposit", "application_fee": "application fee",
    "is_rent_stabilized": "rent stabilization", "laundry": "laundry", "sqft": "size",
    "walkup_or_elevator": "elevator or walk-up", "nearest_subway": "nearest subway",
    "utilities_included": "utilities", "floor": "floor",
}

_run_lock = threading.Lock()    # one sweep / batch action at a time (scheduler and buttons)


# --------------------------------------------------------------------------- #
#  Reading                                                                     #
# --------------------------------------------------------------------------- #
def _epoch(value) -> Optional[float]:
    if not value:
        return None
    try:
        t = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.timestamp()


def _history(conn, refs) -> dict:
    """{StreetEasy listing ID: [event rows, newest first]} for these IDs."""
    refs = sorted({str(r) for r in refs if r})
    out: dict = {}
    for i in range(0, len(refs), 500):
        chunk = refs[i:i + 500]
        rows = conn.execute(
            "SELECT id, event_date, event_type, price, source_listing_ref, created_at FROM property_history "
            f"WHERE source_listing_ref IN ({','.join('?' * len(chunk))})", chunk).fetchall()
        for r in rows:
            out.setdefault(r["source_listing_ref"], []).append(dict(r))
    for ref, rows in out.items():
        # newest date first; on one date the row learned later; within one capture SE's order
        rows.sort(key=lambda r: (r["id"]))
        rows.sort(key=lambda r: (_epoch(r["created_at"]) or 0), reverse=True)
        rows.sort(key=lambda r: (r["event_date"] or ""), reverse=True)
    return out


def _search_sessions(conn) -> dict:
    """{listing id: (index of the last search session that showed it, that session's start)}. A
    session is a run of search sightings with no gap longer than SESSION_GAP_S."""
    rows = conn.execute("SELECT listing_id, captured_at FROM listing_observations "
                        "WHERE page_kind = 'search'").fetchall()
    seen = sorted(((_epoch(r["captured_at"]) or 0), r["listing_id"]) for r in rows)
    out, index, start, prev = {}, -1, None, None
    for t, lid in seen:
        if prev is None or t - prev > SESSION_GAP_S:
            index, start = index + 1, t
        prev = t
        out[lid] = (index, start)
    return out


def _last_seen_by_kind(conn) -> dict:
    """{'search': {listing id: last search sighting}, 'detail': {listing id: last own detail capture}}."""
    out = {"search": {}, "detail": {}}
    rows = conn.execute("SELECT listing_id, page_kind, MAX(captured_at) AS at FROM listing_observations "
                        "WHERE page_kind IN ('search', 'detail') GROUP BY listing_id, page_kind").fetchall()
    for r in rows:
        out[r["page_kind"]][r["listing_id"]] = r["at"]
    return out


def _photo_counts(conn) -> dict:
    rows = conn.execute("SELECT listing_id, COUNT(*) AS n FROM listing_media WHERE variant = 'gallery' "
                        "GROUP BY listing_id").fetchall()
    return {r["listing_id"]: int(r["n"]) for r in rows}


def _se_id(listing, facts) -> Optional[str]:
    se = (facts.get(listing.id) or {}).get("se_id")
    return str(se) if se else None


def _newest_event(history, se_id) -> Optional[dict]:
    rows = history.get(str(se_id)) if se_id else None
    return rows[0] if rows else None


def off_evidence(listing, se_id, history, seen) -> Optional[dict]:
    """What StreetEasy's history says about this listing leaving the market, or None when its
    newest event is not an off-market one (or Nest holds no history for it). ``seen`` is
    ``_last_seen_by_kind``. ``contradicted`` is set when a search page showed the listing after
    Nest learned the event (its own detail page captured later re-confirms it)."""
    rows = history.get(str(se_id)) if se_id else None
    if not rows:
        return None
    top = rows[0]
    kind = (top.get("event_type") or "").lower()
    if kind not in OFF_EVENTS:
        return None
    learned = top.get("created_at")
    own_detail = seen["detail"].get(listing.id)
    if own_detail and (_epoch(own_detail) or 0) > (_epoch(learned) or 0):
        learned = own_detail                           # its own page, captured later, still ends here
    search = seen["search"].get(listing.id)
    contradicted = bool(search and (_epoch(search) or 0) > (_epoch(learned) or 0))
    date = top.get("event_date") or "an unknown date"
    return {"event": kind, "label": OFF_EVENTS[kind], "event_date": top.get("event_date"),
            "learned_at": learned, "se_id": str(se_id), "seen_again": search if contradicted else None,
            "contradicted": contradicted, "key": f"off:{se_id}:{top.get('event_date') or ''}:{kind}",
            "why": f"StreetEasy's history of this listing says {OFF_EVENTS[kind]} on {date}."}


def _log_state(conn) -> dict:
    """Everything a person (or the sweep) decided, from the append-only decision_log."""
    keeps, last_move, sweeps, moves = set(), {}, [], []
    rows = conn.execute("SELECT id, listing_id, summary, payload, created_at FROM decision_log "
                        "WHERE event_type = ? ORDER BY id", (EVENT,)).fetchall()
    for r in rows:
        try:
            p = json.loads(r["payload"] or "{}")
        except ValueError:
            continue
        action = p.get("action")
        if action == "sweep":
            sweeps.append({**p, "row_id": r["id"], "at": r["created_at"], "summary": r["summary"]})
            continue
        lid = r["listing_id"]
        if lid is None:
            continue
        if action == "keep" or (action == "restore" and p.get("by") != BY_SWEEP):
            for k in [p.get("key")] + list(p.get("keys") or []):
                if k:
                    keeps.add((lid, k))                # a person said: not for this evidence
        if action in ("retire", "restore"):
            mv = {**p, "row_id": r["id"], "at": r["created_at"], "summary": r["summary"], "listing_id": lid}
            last_move[lid] = mv
            moves.append(mv)
    return {"keeps": keeps, "last_move": last_move, "sweeps": sweeps, "moves": moves}


def _window(listing, facts) -> Optional[tuple]:
    """G16's live window: (start, end) as epoch seconds, or None when Nest cannot tell."""
    from .domain import dedup
    return dedup._window(listing, facts.get(listing.id) or {})


def _se_num(f) -> int:
    se = str((f or {}).get("se_id") or "")
    return int(se) if se.isdigit() else -1


def _day(epoch) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%d") if epoch else "?"


def replace_guards(old, new, photos) -> list:
    """Why the older listing must not leave by itself: what only it holds, or a fact the two
    disagree on (a market value like rent is history, not a disagreement)."""
    from .domain import dedup

    out = []
    if old.status in REACTED:
        out.append(f"Alyssa marked the older listing {old.status}")
    only = [FIELD_LABELS.get(f, f) for f in dedup._UNION_FIELDS
            if dedup._known_val(f, getattr(old, f, None)) and not dedup._known_val(f, getattr(new, f, None))]
    if only:
        out.append("only the older listing knows: " + ", ".join(only))
    po, pn = photos.get(old.id, 0), photos.get(new.id, 0)
    if po > pn:
        out.append(f"the older listing has {po} photo{'s' if po != 1 else ''}, the newer {pn}")
    if (old.notes or "").strip() and not (new.notes or "").strip():
        out.append("only the older listing has a description")
    _, conflicts = dedup.union_view([new, old])
    for c in conflicts:
        if c.get("kind") == "conflict":
            vals = " vs ".join(str(v) for v in c["values"])
            out.append(f"the two disagree on {FIELD_LABELS.get(c['field'], c['field'])} ({vals})")
    return out


def plan(repo) -> dict:
    """What a sweep would do now, without doing it: ``auto`` moves, ``restores`` (listings the
    sweep moved whose evidence is gone), and ``proposals`` that wait for the maker, plus the
    duplicate review it was read from."""
    from . import services
    from .domain import dedup

    everything = repo.list_listings()
    by_id = {l.id: l for l in everything}
    active = [l for l in everything if l.status in ACTIVE]
    retired = [l for l in everything if l.status in RETIRED]
    facts = repo.identity_facts([l.id for l in active + retired])
    conn = repo._conn()
    try:
        state = _log_state(conn)
        history = _history(conn, [(facts.get(l.id) or {}).get("se_id") for l in active + retired])
        seen = _last_seen_by_kind(conn)
        sessions = _search_sessions(conn)
        photos = _photo_counts(conn)
    finally:
        conn.close()
    keeps, last_move = state["keeps"], state["last_move"]
    auto, restores, proposals, taken = [], [], [], set()

    # 1. StreetEasy says the listing left the market.
    for l in active:
        ev = off_evidence(l, _se_id(l, facts), history, seen)
        if ev is None or ev["contradicted"] or (l.id, ev["key"]) in keeps:
            continue
        mv = {"kind": OFF_MARKET, "listing_id": l.id, "key": ev["key"], "why": ev["why"],
              "evidence": {k: ev[k] for k in ("event", "event_date", "learned_at", "se_id")},
              "status_from": l.status, "status_to": OFF_MARKET, "guards": []}
        if l.status in REACTED:
            mv["guards"] = [f"Alyssa marked it {l.status}"]
            proposals.append(mv)
        else:
            auto.append(mv)
            taken.add(l.id)

    # 2. The apartment was listed again: in a fold (one apartment), an older listing that was never on
    #    the market together with the newest one. Two ads live together (a cross-post, or one ad seen
    #    twice) stay one folded card on the list and never go to the shelf (D8).
    info = services.compute_dedup(repo)
    dfacts = info.get("facts") or {}
    confirmed = {frozenset(p) for p in repo.confirmed_pairs()}
    rep_kept = {lid for lid, k in keeps if k.startswith(f"rep:{lid}>")}
    for fold in info["folds"]:
        members = [by_id[i] for i in fold if i in by_id and by_id[i].status in ACTIVE]
        if len(members) < 2:
            continue
        wins = {m.id: _window(m, dfacts) for m in members}
        known = [m for m in members if wins[m.id]]
        if not known:
            continue
        keeper = max(known, key=lambda m: (wins[m.id][0], _se_num(dfacts.get(m.id)), m.id))
        if keeper.id in taken:
            continue                                   # the newest listing itself left the market
        fk = dfacts.get(keeper.id) or {}
        for m in members:
            if m.id == keeper.id or m.id in taken:
                continue
            key = f"rep:{m.id}>{keeper.id}"
            if (m.id, key) in keeps:
                continue
            together = dedup.live_together(m, keeper, dfacts.get(m.id) or {}, fk)
            if together:
                continue                               # both live: one folded card, not an expiry
            # Proof the older one was gone: it was seen in a search once, and a LATER search session
            # showed the newer one and not it (its last session is earlier).
            sm, sk = sessions.get(m.id), sessions.get(keeper.id)
            gone = together is False and sm is not None and sk is not None and sk[0] > sm[0]
            if together is False and not gone:
                continue                               # never seen together, but no proof it left
            if frozenset((m.id, keeper.id)) in confirmed:
                reason = "the maker merged them as the same place"
            else:
                reasons = dedup.dup_confidence(keeper, m, fa=fk, fb=dfacts.get(m.id))[1]
                reason = reasons[0] if reasons else "the same apartment"
            guards = replace_guards(m, keeper, photos)
            if together is None:
                guards.insert(0, "Nest cannot tell whether the two were on the market at the same time")
                why = f"The apartment may have been listed again as #{keeper.id} ({reason})."
            else:
                why = (f"The apartment was listed again as #{keeper.id} (on the market from "
                       f"{_day(wins[keeper.id][0])}). This listing was last in a StreetEasy search on "
                       f"{_day(sm[1])}; the searches from {_day(sk[1])} show #{keeper.id} and not it "
                       f"({reason}).")
                if (m.rent or 0) > (keeper.rent or 0) > 0:
                    guards.insert(0, "the older listing asked a higher rent, so a later search's price "
                                     "limit may have left it out")
            if -1 < _se_num(fk) < _se_num(dfacts.get(m.id)):
                guards.insert(0, "the StreetEasy IDs say this listing is the newer advertisement")
            if m.id in rep_kept:
                guards.append("the maker kept it listed before")
            mv = {"kind": REPLACED, "listing_id": m.id, "keeper_id": keeper.id, "key": key, "why": why,
                  "evidence": {"keeper_id": keeper.id, "reason": reason},
                  "status_from": m.status, "status_to": REPLACED, "guards": guards}
            if guards:
                proposals.append(mv)
            else:
                auto.append(mv)
                taken.add(m.id)

    # 3. Possible duplicates: flagged pairs a person decides (merge, or not the same).
    for a, b, level, reasons in info["suggestions"]:
        if level == "medium" and a in by_id and b in by_id:
            pair = tuple(sorted((a, b)))
            proposals.append({"kind": "duplicate", "listing_id": pair[0], "pair": pair,
                              "key": f"dup:{pair[0]}-{pair[1]}", "why": "; ".join(reasons), "guards": []})

    # 4. Back on the market: a listing moved for StreetEasy's history whose evidence is gone.
    for l in retired:
        mv = last_move.get(l.id)
        if not mv or mv.get("action") != "retire" or mv.get("kind") != OFF_MARKET or l.status != OFF_MARKET:
            continue
        ev = off_evidence(l, _se_id(l, facts), history, seen)
        if ev is not None and not ev["contradicted"]:
            continue                                   # still off the market
        if ev is None:
            why = "StreetEasy's history no longer shows it off the market."
            changed_at = (_newest_event(history, _se_id(l, facts)) or {}).get("created_at")
        else:
            why = f"A StreetEasy search showed it again on {str(ev['seen_again'])[:10]}."
            changed_at = ev["seen_again"]
        if mv.get("by") != BY_SWEEP and (_epoch(changed_at) or 0) <= (_epoch(mv.get("at")) or 0):
            continue                                   # a person's move holds until something newer
        stamp = "".join(ch for ch in str(changed_at or "") if ch.isdigit())[:14]   # the evidence, not the move
        back = {"kind": "back", "listing_id": l.id, "key": f"back:{l.id}:{mv['row_id']}:{stamp}", "why": why,
                "status_from": OFF_MARKET, "status_to": mv.get("prior_status") or "active",
                "undoes": mv.get("key"), "guards": []}
        if (l.id, back["key"]) in keeps:
            continue
        if mv.get("by") == BY_SWEEP:
            restores.append(back)
        else:
            back["guards"] = ["the maker moved it by hand"]
            proposals.append(back)

    return {"auto": auto, "restores": restores, "proposals": proposals, "dedup": info,
            "facts": dfacts, "by_id": by_id, "state": state, "photos": photos}


# --------------------------------------------------------------------------- #
#  Writing                                                                     #
# --------------------------------------------------------------------------- #
def _summary_for(mv) -> str:
    lid = mv["listing_id"]
    if mv["kind"] == OFF_MARKET:
        return f"Listing {lid} moved to Off market: {mv['why']}"
    if mv["kind"] == REPLACED:
        return f"Listing {lid} moved to Off market: the apartment was listed again as {mv['keeper_id']}."
    return f"Listing {lid} back from Off market: {mv['why']}"


def _write(repo, moves, *, by, sweep_id=None, note="") -> list:
    """Apply moves in ONE transaction. Each is a compare-and-set on the status the plan read, so a
    click that landed in between (her like, another sweep) wins and the move is skipped."""
    done = []
    if not moves:
        return done
    conn = repo._conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        for mv in moves:
            restore = mv["kind"] == "back"
            cur = conn.execute("UPDATE listings SET status = ? WHERE id = ? AND status = ?",
                               (mv["status_to"], mv["listing_id"], mv["status_from"]))
            if cur.rowcount != 1:
                continue
            payload = {"action": "restore" if restore else "retire", "kind": mv["kind"],
                       "key": (mv.get("undoes") or mv["key"]) if restore else mv["key"], "by": by,
                       "prior_status": mv["status_from"], "status": mv["status_to"], "why": mv["why"]}
            for k in ("keeper_id", "evidence", "keys"):
                if mv.get(k) is not None:
                    payload[k] = mv[k]
            if sweep_id:
                payload["sweep_id"] = sweep_id
            if note:
                payload["note"] = note
            conn.execute("INSERT INTO decision_log (event_type, summary, listing_id, payload, created_at) "
                         "VALUES (?,?,?,?,?)",
                         (EVENT, _summary_for(mv), mv["listing_id"], json.dumps(payload), utcnow_iso()))
            done.append(mv)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    return done


def _log(repo, summary, payload, listing_id=None) -> None:
    from .models import DecisionLog
    repo.log_decision(DecisionLog(event_type=EVENT, summary=summary, listing_id=listing_id, payload=payload))


def get_state(repo) -> dict:
    s = repo.get_settings().get(STATE_KEY)
    return dict(s) if isinstance(s, dict) else {}


def _sweep_locked(repo, trigger, harvest_run=None) -> dict:
    p = plan(repo)
    sweep_id = uuid.uuid4().hex[:12]
    done = _write(repo, p["auto"], by=BY_SWEEP, sweep_id=sweep_id)
    back = _write(repo, p["restores"], by=BY_SWEEP, sweep_id=sweep_id)
    off = sum(1 for m in done if m["kind"] == OFF_MARKET)
    rep = sum(1 for m in done if m["kind"] == REPLACED)
    waiting = len(p["proposals"])
    parts = [f"{off} left the market", f"{rep} listed again"]
    if back:
        parts.append(f"{len(back)} back on the market")
    summary = f"Tidy sweep ({trigger}): " + ", ".join(parts) + f"; {waiting} wait for the maker."
    out = {"action": "sweep", "sweep_id": sweep_id, "trigger": trigger,
           "retired": [{"id": m["listing_id"], "kind": m["kind"]} for m in done],
           "restored": [m["listing_id"] for m in back], "proposals": waiting}
    _log(repo, summary, out)
    state = get_state(repo)
    state.update({"last_sweep_at": utcnow_iso(), "last_sweep_id": sweep_id, "last_trigger": trigger})
    if harvest_run:
        state["last_harvest_run"] = harvest_run
    repo.set_setting(STATE_KEY, state)
    return {**out, "summary": summary}


def sweep(repo, trigger="button", harvest_run=None, wait: float = 30.0) -> Optional[dict]:
    """Run the sweep now: the strong moves and the back-on-the-market restores happen, the rest
    is left as proposals. None when another sweep or batch action held the lock past ``wait``."""
    if not _run_lock.acquire(timeout=wait):
        return None
    try:
        return _sweep_locked(repo, trigger, harvest_run)
    finally:
        _run_lock.release()


def apply(repo, keys, wait: float = 30.0) -> Optional[dict]:
    """The maker applies proposals (by key, from the page): an expired listing moves, a possible
    duplicate is merged, a listing back on the market returns. A key the fresh plan no longer has
    changed since the page was loaded and is skipped. A sweep follows, so a merged pair whose
    older listing holds nothing the newer lacks is tidied in the same click."""
    from . import services

    if not _run_lock.acquire(timeout=wait):
        return None
    try:
        p = plan(repo)
        index = {m["key"]: m for m in p["proposals"]}
        chosen = [index[k] for k in dict.fromkeys(keys) if k in index]
        for d in (m for m in chosen if m["kind"] == "duplicate"):
            services.dedup_action(repo, "merge", pair=d["pair"], note="merged on the tidy page")
        moved = _write(repo, [m for m in chosen if m["kind"] != "duplicate"], by=BY_MAKER)
        merged = sum(1 for m in chosen if m["kind"] == "duplicate")
        after = _sweep_locked(repo, "after the maker's changes")
        return {"applied": len(moved) + merged, "skipped": len(set(keys)) - len(moved) - merged,
                "sweep": after}
    finally:
        _run_lock.release()


def keep(repo, keys, wait: float = 30.0) -> Optional[dict]:
    """The maker keeps listings a proposal would move: recorded, so the same evidence never asks
    again (new evidence can). A possible duplicate kept apart is dismissed as not the same."""
    from . import services

    if not _run_lock.acquire(timeout=wait):
        return None
    try:
        p = plan(repo)
        index = {m["key"]: m for m in p["proposals"]}
        for a, b in weak_pairs(p["dedup"]):             # a weak match can be set apart too
            index[f"weak:{a}-{b}"] = {"kind": "duplicate", "pair": (a, b), "listing_id": a}
        kept = 0
        for k in dict.fromkeys(keys):
            m = index.get(k)
            if m is None:
                continue
            if m["kind"] == "duplicate":
                services.dedup_action(repo, "dismiss", pair=m["pair"], note="kept apart on the tidy page")
            else:
                what = {"back": "stays on the Off market shelf",
                        OFF_MARKET: "stays listed", REPLACED: "both stay listed"}[m["kind"]]
                _log(repo, f"Listing {m['listing_id']}: the maker kept it as it is ({what}).",
                     {"action": "keep", "kind": m["kind"], "key": k, "by": BY_MAKER},
                     listing_id=m["listing_id"])
            kept += 1
        return {"kept": kept, "skipped": len(set(keys)) - kept}
    finally:
        _run_lock.release()


def _current_off_keys(repo, listings) -> dict:
    """{listing id: the off-market evidence key that holds for it now} (only where one does)."""
    if not listings:
        return {}
    facts = repo.identity_facts([l.id for l in listings])
    conn = repo._conn()
    try:
        history = _history(conn, [(facts.get(l.id) or {}).get("se_id") for l in listings])
        seen = _last_seen_by_kind(conn)
    finally:
        conn.close()
    out = {}
    for l in listings:
        ev = off_evidence(l, _se_id(l, facts), history, seen)
        if ev is not None:
            out[l.id] = ev["key"]
    return out


def _restore_locked(repo, listing_ids, note="", sweep_id=None) -> list:
    conn = repo._conn()
    try:
        state = _log_state(conn)
        rows = {r["id"]: r["status"] for r in conn.execute(
            "SELECT id, status FROM listings WHERE status IN (?, ?)", RETIRED).fetchall()}
    finally:
        conn.close()
    ids = [lid for lid in dict.fromkeys(int(i) for i in listing_ids) if lid in rows]
    off_keys = _current_off_keys(repo, [l for l in (repo.get_listing(i) for i in ids) if l])
    moves = []
    for lid in ids:
        status = rows[lid]
        mv = state["last_move"].get(lid) or {}
        if sweep_id and not (mv.get("action") == "retire" and mv.get("sweep_id") == sweep_id):
            continue
        moved = mv.get("action") == "retire" and mv.get("status") == status
        # A person's put-back covers every rule as of now: the evidence that moved it, the
        # off-market evidence that holds now, and any "listed again" (rep:<id>>*); new evidence
        # can still ask, and "listed again" only as a question.
        keys = [k for k in (off_keys.get(lid), f"rep:{lid}>*") if k]
        moves.append({"kind": "back", "listing_id": lid, "status_from": status,
                      "status_to": (mv.get("prior_status") if moved else None) or "active",
                      "undoes": mv.get("key") if moved else None, "key": f"restore:{lid}", "keys": keys,
                      "why": "the maker put it back" + (f" ({note})" if note else "") + "."})
    return _write(repo, moves, by=BY_MAKER, note=note)


def restore(repo, listing_ids, note="", wait: float = 30.0) -> Optional[dict]:
    """The maker puts listings back from the Off market shelf, each to the status it had before.
    What would move it now is recorded as kept, so the sweep does not move it again for that
    evidence (new evidence still can)."""
    if not _run_lock.acquire(timeout=wait):
        return None
    try:
        done = _restore_locked(repo, listing_ids, note=note)
        return {"restored": len(done), "skipped": len(set(listing_ids)) - len(done)}
    finally:
        _run_lock.release()


def undo_sweep(repo, sweep_id, wait: float = 30.0) -> Optional[dict]:
    """Undo one sweep where it still stands: what it moved to the shelf goes back to the list, and
    what it put back on the list returns to the shelf. Both are recorded as the maker's choice."""
    if not _run_lock.acquire(timeout=wait):
        return None
    try:
        conn = repo._conn()
        try:
            state = _log_state(conn)
            status = {r["id"]: r["status"] for r in conn.execute("SELECT id, status FROM listings").fetchall()}
        finally:
            conn.close()
        mine = {lid: mv for lid, mv in state["last_move"].items() if mv.get("sweep_id") == sweep_id}
        retired = [lid for lid, mv in mine.items() if mv.get("action") == "retire"]
        done = _restore_locked(repo, retired, note=f"undo of sweep {sweep_id}", sweep_id=sweep_id)
        again = [{"kind": mv.get("prior_status") or OFF_MARKET, "listing_id": lid, "key": mv.get("key") or "",
                  "status_from": mv.get("status"), "status_to": mv.get("prior_status") or OFF_MARKET,
                  "why": f"the maker undid sweep {sweep_id}, which had put it back."}
                 for lid, mv in mine.items()
                 if mv.get("action") == "restore" and mv.get("by") == BY_SWEEP and status.get(lid) == mv.get("status")
                 and (mv.get("prior_status") or OFF_MARKET) in RETIRED]
        back = _write(repo, again, by=BY_MAKER, note=f"undo of sweep {sweep_id}")
        return {"restored": len(done), "reshelved": len(back)}
    finally:
        _run_lock.release()


# --------------------------------------------------------------------------- #
#  The schedule: after each Harvest run, and once a day                         #
# --------------------------------------------------------------------------- #
def _latest_finished_harvest() -> Optional[str]:
    try:
        from . import harvest
        runs = harvest.history(1)
    except Exception:
        return None
    if not runs or runs[0].get("alive"):
        return None
    run_id = runs[0]["id"]
    try:
        paths = harvest._paths(run_id)
        if harvest._read_json(paths["status"]).get("phase") in ("done", "stopped"):
            return run_id                              # the script wrote its final report
        # No final report: a run this server did not start (a terminal), or one that died. Wait
        # until its files have been quiet for a while before taking it as finished.
        quiet = [time.time() - f.stat().st_mtime for f in paths.values() if f.exists()]
        return run_id if quiet and min(quiet) > HARVEST_QUIET_S else None
    except Exception:
        return None


def due(repo, now: Optional[float] = None) -> Optional[tuple]:
    """(trigger, harvest run id or None) when a sweep is due on this database, else None."""
    now = time.time() if now is None else now
    state = get_state(repo)
    run = _latest_finished_harvest()
    if run and run != state.get("last_harvest_run") and state.get("last_sweep_at"):
        return ("after Harvest run " + run, run)
    last = _epoch(state.get("last_sweep_at"))
    if last is None or now - last >= DAILY_S:
        return ("daily", run)
    return None


def next_daily_at(repo) -> Optional[str]:
    last = _epoch(get_state(repo).get("last_sweep_at"))
    if last is None:
        return None
    return datetime.fromtimestamp(last + DAILY_S, tz=timezone.utc).isoformat(timespec="minutes")


def tick() -> Optional[dict]:
    """One look by the scheduler, on the active database."""
    from . import databases, db
    from .repository import Repository

    if databases.changing():
        return None
    with db.pinned(db.active_path()):
        repo = Repository()
        d = due(repo)
        if d is None:
            return None
        return sweep(repo, trigger=d[0], harvest_run=d[1], wait=1.0)


_sched = {"thread": None, "stop": None}


def start_scheduler() -> bool:
    if not AUTO_START or (_sched["thread"] is not None and _sched["thread"].is_alive()):
        return False
    stop = threading.Event()

    def loop():
        if stop.wait(FIRST_TICK_S):
            return
        while True:
            try:
                tick()
            except Exception:
                log.exception("tidy sweep failed")
            if stop.wait(TICK_S):
                return

    t = threading.Thread(target=loop, daemon=True, name="nest-tidy-scheduler")
    _sched.update(thread=t, stop=stop)
    t.start()
    return True


def stop_scheduler(timeout: float = 5.0) -> None:
    if _sched["stop"] is not None:
        _sched["stop"].set()
    if _sched["thread"] is not None:
        _sched["thread"].join(timeout)
    _sched.update(thread=None, stop=None)


def scheduler_running() -> bool:
    return _sched["thread"] is not None and _sched["thread"].is_alive()


# --------------------------------------------------------------------------- #
#  What the pages show                                                          #
# --------------------------------------------------------------------------- #
def retired_count(repo) -> int:
    conn = repo._conn()
    try:
        return int(conn.execute("SELECT COUNT(*) AS c FROM listings WHERE status IN (?, ?)",
                                RETIRED).fetchone()["c"])
    finally:
        conn.close()


def last_moves(repo, listing_ids) -> dict:
    """{listing id: the last tidy move (retire or restore)} for these listings."""
    conn = repo._conn()
    try:
        state = _log_state(conn)
    finally:
        conn.close()
    want = {int(i) for i in listing_ids}
    return {lid: mv for lid, mv in state["last_move"].items() if lid in want}


def weak_pairs(info) -> list:
    """Low pairs that are not known to be different apartments: weak matches."""
    distinct = {tuple(p) for p in info.get("distinct") or []}
    return [tuple(sorted((a, b))) for a, b, level, _ in info["suggestions"]
            if level == "low" and tuple(sorted((a, b))) not in distinct]


def evidence_row(listing, facts, photos) -> dict:
    """G16: the facts a person compares before merging or keeping two listings apart (one row)."""
    from .domain import dedup

    f = facts.get(listing.id) or {}
    attrs = listing.attributes or {}
    unit = dedup.unit_token(listing) or ("" if f.get("provisional") else (f.get("unit_number") or ""))
    first, last = (f.get("first_seen") or "")[:10], (f.get("last_seen") or "")[:10]
    return {"unit": unit or "none", "rent": listing.rent, "beds": listing.bedrooms, "baths": attrs.get("baths"),
            "sqft": listing.sqft, "broker": attrs.get("listed_by") or "", "se_id": f.get("se_id") or "",
            "seen": first if first == last else f"{first} to {last}", "locality": f.get("locality") or "",
            "posted": str(attrs.get("on_market_at") or "")[:10], "photos": photos.get(listing.id, 0),
            "described": bool((listing.notes or "").strip())}


def review(repo) -> dict:
    """Everything the Duplicates & off market page shows, read fresh."""
    from . import services
    from .domain import dedup

    p = plan(repo)
    by_id, facts, photos, info, state = p["by_id"], p["facts"], p["photos"], p["dedup"], p["state"]
    scores: dict = {}

    def row(lid):
        if lid not in scores:
            scores[lid] = repo.latest_score(lid)
        l = by_id[lid]
        return {"listing": l, "score": scores[lid], "evidence": evidence_row(l, facts, photos)}

    groups = {OFF_MARKET: [], "back": [], REPLACED: [], "duplicate": []}
    for m in p["proposals"]:
        item = {**m, "a": row(m["listing_id"])}
        if m["kind"] == REPLACED:
            item["b"] = row(m["keeper_id"])
        elif m["kind"] == "duplicate":
            item["b"] = row(m["pair"][1])
        groups[m["kind"]].append(item)

    upcoming = {m["listing_id"]: m for m in p["auto"]}
    folds = []
    for fold in info["folds"]:
        present = sorted((by_id[i] for i in fold if i in by_id),
                         key=lambda x: services.recency_key(facts, x), reverse=True)
        if len(present) < 2:
            continue
        _, conflicts = dedup.union_view(present)
        reasons = dedup.dup_confidence(present[0], present[1], fa=facts.get(present[0].id),
                                       fb=facts.get(present[1].id))[1]
        folds.append({"group_id": f"dg-{min(x.id for x in present)}", "members": [row(x.id) for x in present],
                      "conflicts": conflicts, "reasons": reasons,
                      "upcoming": [upcoming[x.id] for x in present if x.id in upcoming],
                      "waiting": [m for m in groups[REPLACED] if m["listing_id"] in {x.id for x in present}]})

    weak = []
    reasons_of = {tuple(sorted((a, b))): r for a, b, _, r in info["suggestions"]}
    for a, b in weak_pairs(info):
        if a in by_id and b in by_id:
            weak.append({"key": f"weak:{a}-{b}", "a": row(a), "b": row(b), "reasons": reasons_of.get((a, b), [])})
    different = []
    for a, b in info.get("distinct") or []:
        if a in by_id and b in by_id:
            different.append({"a": by_id[a], "b": by_id[b], "reasons": reasons_of.get((a, b), [])})

    last_move = state["last_move"]
    recent = []
    for mv in reversed(state["moves"][-40:]):
        l = by_id.get(mv["listing_id"])
        if l is None:
            continue
        current = last_move.get(l.id, {}).get("row_id") == mv["row_id"]
        recent.append({**mv, "listing": l,
                       "on_shelf": current and mv.get("action") == "retire" and l.status == mv.get("status")})
    sweeps = []
    for s in reversed(state["sweeps"][-6:]):
        # what this sweep did that still stands (moved to the shelf, or put back on the list)
        still = [lid for lid, mv in last_move.items() if mv.get("sweep_id") == s.get("sweep_id")
                 and mv.get("by") == BY_SWEEP and by_id.get(lid) and by_id[lid].status == mv.get("status")]
        sweeps.append({**s, "undoable": len(still)})
    return {"proposals": groups, "n_proposals": len(p["proposals"]), "upcoming": p["auto"],
            "upcoming_back": p["restores"], "folds": folds, "weak": weak, "different": different,
            "recent": recent, "sweeps": sweeps, "n_active": len(info["active"]),
            "n_shelf": sum(1 for l in by_id.values() if l.status in RETIRED),
            "state": get_state(repo), "next_daily_at": next_daily_at(repo),
            "scheduler": scheduler_running()}


def shelf(repo) -> dict:
    """The Off market shelf: every retired listing with why, when and by whom it moved."""
    rows = repo.list_listings(statuses=list(RETIRED))
    moves = last_moves(repo, [l.id for l in rows])
    out = {OFF_MARKET: [], REPLACED: []}
    for l in rows:
        mv = moves.get(l.id) if (moves.get(l.id) or {}).get("action") == "retire" else None
        out[l.status].append({"listing": l, "score": repo.latest_score(l.id), "move": mv})
    for k in out:
        out[k].sort(key=lambda r: ((r["move"] or {}).get("at") or "", r["listing"].id), reverse=True)
    return out
