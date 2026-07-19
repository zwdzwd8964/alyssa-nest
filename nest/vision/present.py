"""G14 — read-side PRESENTATION of the existing vision data (never a score/ranking input).

This module DERIVES what the product surfaces show from vision data that was already mined:
the ``vision_profile.<engine>`` rollup in ``listings.attributes`` + the per-image ``media_vision``
rows. It writes NOTHING, calls no vision API ($0), and — the load-bearing red-line — imports
NOTHING from ``nest.scoring`` or ``nest.recommend`` and is imported by neither, so a vision value
can never reach ``ScoreResult.metrics`` or the ``top_picks`` ranking (INV-1). Every key it emits is
namespaced (``rooms_``/``photo_``/``vision_``) and NEVER reuses ``coverage``/``confidence``/
``known_dims``/``total`` — the live metrics keys ``recommend.conf_rank`` sorts on.

Honesty invariants folded in from the G14 tournament (I2):

- ``raw_only`` is a first-class "we couldn't read this photo" state — EXCLUDED from weighting AND
  from the coverage arithmetic; never swept into a low weight, never given a fabricated label.
- The interior-discernment (qu-wei-cun-zhen) marker is COVERAGE-based and heavily SUPPRESSED: silent unless we analyzed the
  WHOLE available gallery (our K=8 prefilter dropped none), ``raw_only`` is small, ``other`` does not
  dominate, and we could place at most one core room. Its claim is about OUR label confidence, never
  the listing's coverage or the broker's intent — because ``other`` (~31% of the corpus) is often a
  real room, so a marker that treated ``other`` as "not interior" would falsely accuse studios.
- Rooms are ALWAYS interior-filtered before any surface names them; an absence is hedged to our read.
- Missing / empty / unread vision degrades to NOTHING on every surface (never a fabricated label).
"""
from __future__ import annotations

from . import store

# The production engine (the Human's G12 Pick). All reads are scoped to it.
ENGINE = "vision_ledger_v1"

# Interior rooms in importance/display order; CORE == engines._EXPECTED_ROOMS (the coverage set).
INTERIOR = ("kitchen", "living_room", "bedroom", "bathroom", "dining")
CORE = ("kitchen", "bathroom", "bedroom", "living_room")

# NOTE (G14): the design's §2 "soft reliability-aware relevance weights" were CUT before ship — on the
# single production engine room_type carries no per-photo confidence, so `trust` degenerated to a
# constant and the weight became a static category lookup no surface consumed (a dead mechanic the
# tester flagged). What ships instead is the coverage hero + per-photo labels; room ordering is the
# fixed INTERIOR tuple and 'other' muting is an explicit rule. A future confidenced / multi-engine setup
# can reintroduce weights behind a real trust signal (an architect change-request tracks the doc fix).

# Marker suppression gates (all must pass for the marker to fire).
MARKER_MIN_ANALYZED = 3
MARKER_MIN_AVAILABLE = 4
MARKER_OTHER_CAP = 0.40               # if 'other' is >= this share, we can't tell thin from unlabelled
MARKER_MAX_ROOMS = 1                  # fires only when we could place at most ONE distinct interior room

_HUMAN = {"living_room": "living room", "building_common": "building common"}


def _humanize(room):
    return _HUMAN.get(room, (room or "").replace("_", " "))


def _title(room):
    s = _humanize(room)
    return s[:1].upper() + s[1:] if s else s


def _profile(listing, engine=ENGINE):
    """The stored aggregate rollup for this engine, or None when there is no usable vision."""
    attrs = getattr(listing, "attributes", None) or {}
    vp = attrs.get("vision_profile")
    if not isinstance(vp, dict):
        return None
    p = vp.get(engine)
    if not isinstance(p, dict) or (p.get("analyzed_count") or 0) < 1:
        return None
    return p


def _rooms_shown(profile):
    """Interior-filtered, importance-ordered room keys actually covered (never 'other'/exterior)."""
    covered = set(profile.get("rooms_covered") or [])
    return [r for r in INTERIOR if r in covered]


def card_view(listing, engine=ENGINE):
    """PURE (no DB). The card / teaser chip source: humanized interior rooms_shown, or None.

    Reads only the already-loaded ``listing.attributes`` rollup — cheap enough to call per card."""
    p = _profile(listing, engine)
    if p is None:
        return None
    shown = _rooms_shown(p)
    if not shown:
        return None
    return {"rooms_shown": [_humanize(r) for r in shown], "n": len(shown)}


# G15 interior-first card reorder. room_type is ~42% noisy, so the reorder is COARSE: only a
# CONFIDENTLY non-interior label is demoted; 'other' (the largest bucket, often a real interior) and
# any unlabeled/unread photo stay in the FRONT bucket. Display order ONLY — never a fine ranking.
_EXTERIOR_BUCKET = frozenset({"exterior", "building_common"})


def room_by_media(conn, listing_id, engine=ENGINE):
    """{media_id: room_type} from the LATEST media_vision row per photo (append-only dedupe)."""
    latest = {}
    for r in store.list_listing_vision(conn, listing_id, engine):
        latest[r.get("media_id")] = r.get("room_type") or ""
    return latest


def interior_first(photos, room_map):
    """Coarse, STABLE 2-bucket reorder of a listing's OWN photos: interior-ish first, confidently-
    exterior after; original order preserved within each bucket. Returns a NEW list with the SAME
    set of photos (never hides, drops, or fine-ranks one). Display order only — never a score/rank
    input, and only meaningful within a single listing's own gallery."""
    front, back = [], []
    for ph in photos:
        rt = room_map.get(ph.get("media_id"))
        (back if rt in _EXTERIOR_BUCKET else front).append(ph)
    return front + back


def _month_year(rows):
    stamps = [r.get("analyzed_at") for r in rows if r.get("analyzed_at")]
    if not stamps:
        return ""
    latest = max(stamps)
    try:
        from datetime import datetime
        return datetime.fromisoformat(latest).strftime("%b %Y")
    except (TypeError, ValueError):
        return latest[:7]


_TIDY_TRAIL = " ,;:-–—"
_TIDY_CONNECTORS = {"and", "a", "an", "the", "with", "of", "to", "in", "on", "for",
                    "by", "at", "or", "from", "that", "its", "their"}


def _tidy_caption(cap):
    """Present a hard-truncated ledger caption (the engine cuts at 300 chars, often mid-word)
    as a clean summary: trim back to the last whole clause or word and add an ellipsis. A
    complete caption (ends in . ! ?) or a short one (never near the cap) is returned unchanged.
    Display-only — the stored text is untouched (I6); this adds no information, it only stops the
    mid-word cut from reading as broken/missing."""
    if not cap:
        return cap
    if len(cap) < 300:
        return cap.rstrip()                        # engine cuts at 300 -> anything shorter is COMPLETE
    s = cap.rstrip()
    if s[-1] in ".!?":
        return s                                   # the cut happened to land on a sentence end
    cut = max(s.rfind(", "), s.rfind("; "))
    if cut < 0 or cut < 0.75 * len(s):             # no late clause break -> fall back to last word
        cut = s.rfind(" ")
    head = (s[:cut] if cut > 0 else s).rstrip(_TIDY_TRAIL)
    words = head.split(" ")
    while words and words[-1].lower().strip(",;:.") in _TIDY_CONNECTORS:
        words.pop()                                # drop a dangling connector ("... and", "... a")
    head = " ".join(words).rstrip(_TIDY_TRAIL)
    return (head + "…") if head else s


def _photo_label(r):
    """The per-photo read for one media row: {'room', 'muted', 'caption', 'unreadable'}.

    room_type '' -> no chip; 'other' -> a muted 'Room' (never a guessed specific room); raw_only ->
    no chip + an honest 'couldn't be read' note. The caption is re-copied as a derived summary, NOT
    'the observed pixels' (the production caption is image-blind — the photo itself is the proof)."""
    if r.get("parse_status") == "raw_only":
        return {"room": None, "muted": False, "caption": None, "unreadable": True}
    rt = r.get("room_type") or ""
    if not rt:
        room = None
    elif rt == "other":
        room = "Room"
    else:
        room = _title(rt)
    return {"room": room, "muted": rt == "other",
            "caption": _tidy_caption((r.get("caption") or "").strip()) or None, "unreadable": False}


def _photo_notes(analyzed, cap=6):
    """Free-text red_flags surfaced honestly (I2 cuts both ways — over-alarm is also dishonest):
    verbatim, deduped across spelling variants, gated to observed-or-confidence>=0.5 (drops trivia),
    each carrying its basis + cue + a neutral room context, capped with a 'more' count. No invented
    structured flags."""
    seen, items = set(), []
    for r in analyzed:
        rt = r.get("room_type") or ""
        if rt in ("exterior", "view", "building_common"):
            ctx = "exterior / common area"
        elif rt in ("", "other"):
            ctx = "room unclear"
        else:
            ctx = _humanize(rt)
        for rf in (r.get("red_flags") or []):
            name = (rf.get("name") or "").strip()
            if not name:
                continue
            observed = rf.get("basis") == "observed"
            if not observed and (rf.get("confidence") or 0) < 0.5:
                continue
            key = name.lower().replace("_", " ").strip()
            if key in seen:
                continue
            seen.add(key)
            items.append({"text": key, "observed": observed,
                          "cue": (rf.get("cue") or "").strip(), "context": ctx})
    return {"items": items[:cap], "more": max(0, len(items) - cap)}


def listing_view(conn, listing, engine=ENGINE, with_photos=True):
    """Full read-side derivation for a listing (the detail page; also feeds top-picks + welcome).

    Returns None when there is no usable vision. DB is used only to (a) join the per-photo
    ``media_vision`` rows and (b) count the UNCAPPED available gallery photos — the honest marker
    denominator, never a card-truncated photo list (which would silently equal the prefilter cap and
    re-open blaming the broker for OUR drop). ``with_photos=False`` skips the per-photo label/notes
    build for callers that render only the coverage summary (top-picks footnote, welcome note)."""
    p = _profile(listing, engine)
    if p is None:
        return None
    # media_vision is APPEND-ONLY (a re-analysis under a changed image hash mints a new row per
    # media_id, ORDER BY id). Collapse to the LATEST record per photo, so counts can never exceed the
    # gallery size (an I2 over-claim like "Read 6 of 3") and a re-analyzed photo is counted once.
    latest = {}
    for r in store.list_listing_vision(conn, listing.id, engine):
        latest[r.get("media_id")] = r                  # newer id overwrites -> keeps the latest read
    per = list(latest.values())
    analyzed = [r for r in per if r.get("parse_status") == "analyzed"]
    n_analyzed = len(analyzed)
    if n_analyzed < 1:
        return None
    raw_only = sum(1 for r in per if r.get("parse_status") == "raw_only")
    # The marker/provenance DENOMINATOR must use the SAME readable-photo predicate as the selector
    # that produced the numerator. Counting only local_path here while the analyzer reads CDN-only
    # photos too would render an impossible "Read 27 of 0 gallery photos" (an I2 over-claim).
    available = conn.execute(
        "SELECT COUNT(*) FROM listing_media WHERE listing_id=? AND " + store.readable_gallery(),
        (listing.id,)).fetchone()[0]
    dropped = max(0, available - len(per))             # photos the K=8 prefilter dropped pre-analysis
    n_read = min(n_analyzed, available)                # defensive clamp: numerator never exceeds gallery

    # Single-source shown/gaps from the LIVE analyzed rows (not the stored rollup) so the coverage
    # hero can never contradict the per-photo grid on the same page (e.g. "Not shown: bathroom" above
    # a "Bathroom" chip) after a scoped re-analysis leaves the rollup and the rows out of step.
    covered = {(r.get("room_type") or "") for r in analyzed}
    shown = [r for r in INTERIOR if r in covered]        # distinct interior rooms we could clearly place
    gaps = [g for g in CORE if g not in covered]
    other_ct = sum(1 for r in analyzed if (r.get("room_type") or "") == "other")
    other_share = other_ct / n_analyzed

    marker = None
    if (dropped == 0 and raw_only <= n_analyzed / 3 and n_analyzed >= MARKER_MIN_ANALYZED
            and available >= MARKER_MIN_AVAILABLE and other_share < MARKER_OTHER_CAP
            and len(shown) <= MARKER_MAX_ROOMS):
        # The claim is about DISTINCT rooms we could place — the exact quantity the gate keys on — not
        # a photo count (many photos of one kitchen is still one room). 'gallery photos', not 'we read'
        # (available includes any raw_only photos we could NOT read).
        if shown:
            full = ("Across the {a} gallery photos, we could clearly place only one room inside the "
                    "unit (the {r}) — you're seeing less of the actual apartment than usual. Every "
                    "photo is above; read each caption to judge for yourself."
                    ).format(a=available, r=_humanize(shown[0]))
            compact = "We could place only one room inside (the {r}) across {a} photos.".format(
                r=_humanize(shown[0]), a=available)
        else:
            full = ("Across the {a} gallery photos, we couldn't clearly place a single room inside the "
                    "unit — you're seeing less of the actual apartment than usual. Every photo is "
                    "above; read each caption to judge for yourself.").format(a=available)
            compact = "We couldn't clearly place any room inside across {a} photos.".format(a=available)
        marker = {"distinct_rooms": len(shown), "available": available, "full": full, "compact": compact}

    prov = "Read {a} of {t} gallery photos · {e} · {my}".format(
        a=n_read, t=available, e=engine, my=_month_year(analyzed))
    if dropped:
        prov += " · {d} weren't analyzed on our side".format(d=dropped)
    if raw_only:
        prov += " · {r} couldn't be read".format(r=raw_only)

    view = {
        "rooms_shown": [_humanize(r) for r in shown],   # humanized, importance-ordered
        "rooms_shown_raw": shown,                        # raw keys (welcome importance-ranking)
        "gaps": [_humanize(g) for g in gaps],
        "has_gaps": bool(gaps),
        "analyzed": n_analyzed, "available": available, "raw_only": raw_only, "dropped": dropped,
        "marker": marker,
        "provenance": prov,
    }
    if with_photos:                                      # only the detail page renders these
        view["photo_vision"] = {r["media_id"]: _photo_label(r) for r in per}
        view["notes"] = _photo_notes(analyzed)
    return view


def welcome_note(conn, listing, engine=ENGINE):
    """POSITIVE-ONLY projection for the /welcome delight surface: a warm 'you'll see inside' string
    when we confidently see >=2 interior rooms AND the marker would NOT fire AND raw_only is small;
    else None. By construction it returns ONLY a positive string — no gap, marker, or red_flag field
    ever reaches the welcome context, so a warning cannot leak structurally."""
    view = listing_view(conn, listing, engine, with_photos=False)
    if view is None:
        return None
    if view["marker"] is not None or view["raw_only"] > max(1, view["analyzed"] // 3):
        return None
    shown = view["rooms_shown_raw"]
    if len(shown) < 2:
        return None
    return "You'll see inside: " + " · ".join(_humanize(r) for r in shown[:3])
