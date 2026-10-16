"""Vision engine registry + orchestration (mirrors the scoring-engine registry).

Each engine is a competing PROMPT STRATEGY + PIPELINE (the Pick tournament's design
surface). They share the ``VisionResult`` contract (schema.py) and the honesty system
prompt below, so the store / Vision Lab / aggregation are engine-agnostic. Registered
engines: the honest single-pass ``vision_baseline_v1`` control + the tournament
finalists. Orchestration analyzes a listing's gallery photos (cache-first), rolls the
per-image results into a listing visual profile, and NEVER touches scoring (the G10
boundary).
"""
from __future__ import annotations

import hashlib
import os

from ..config import BASE_DIR
from .provider import get_vision_provider, image_content_hash, DEFAULT_MODEL
from .schema import ROOM_TYPES, VISION_SCHEMA, normalize_result
from . import store

# The shared honesty contract, prepended by every engine (I2 + I5, for pixels).
VISION_SYSTEM = (
    "You analyze ONE photo (or a set) from a NYC apartment listing for a single renter, "
    "Alyssa. Report ONLY what is visible. State a directly-visible fact as basis='observed' "
    "with the exact visual cue. Anything you conclude beyond the pixels (condition, appeal, "
    "'feels bright') is basis='inferred' with its cue and an honest confidence 0..1. If you "
    "cannot see a feature, OMIT it — never guess, never fill from priors about NYC apartments. "
    "Surface the BAD as well as the good (dark, cramped, dated, damage) — honesty cuts both "
    "ways. The appeal score is a SUBJECTIVE visual estimate for a workbench only; it must be "
    "explainable by its cues and it never ranks a listing. English only."
)

_ENGINES = {}


def register(cls):
    _ENGINES[cls.name] = cls()
    return cls


def get_vision_engine(name):
    return _ENGINES.get(name) or _ENGINES.get(DEFAULT_ENGINE)


def available_vision_engines():
    """The G10-contract engines the Vision Lab lists, analyzes with "all engines" and measures. The G20
    questionnaire entrants are left out: they are scored by their own gold set, and an "all engines"
    click must not spend on them unasked (I3). They run by name (``questionnaire_engines``)."""
    return sorted(n for n, e in _ENGINES.items() if getattr(e, "contract", "") != "questionnaire")


def questionnaire_engines():
    """The G20 tournament entrants (the shared questionnaire contract), by name."""
    return sorted(n for n, e in _ENGINES.items() if getattr(e, "contract", "") == "questionnaire")


def _resolve_path(local_path):
    """Normalize a stored local_path (which may use a Windows backslash + a project-
    relative prefix) to an absolute path that exists, or None."""
    if not local_path:
        return None
    p = str(local_path).replace("\\", "/")
    for cand in (p, os.path.join(str(BASE_DIR), p)):
        if os.path.exists(cand):
            return cand
    return None


def _image_ref(media):
    """The image to send GPT-5: the LOCAL file path if it exists (offline, preferred),
    else the CDN ``source_url`` — so vision works on a host WITHOUT the local archive
    (e.g. the Railway deploy, where OpenAI fetches the public CDN image). None if neither."""
    return _resolve_path(media.get("local_path")) or media.get("source_url")


def _image_hash(media):
    """A stable per-image cache key: the LOCAL file's content hash when present, else a
    hash of the CDN ``source_url`` (stable per image) — so caching still works on a host
    without the local file."""
    h = image_content_hash(_resolve_path(media.get("local_path")))
    if h:
        return h
    url = media.get("source_url")
    return hashlib.sha256(url.encode("utf-8")).hexdigest() if url else None


class VisionEngine:
    """Base engine = an honest SINGLE-PASS captioner. Subclasses override the prompt
    (``user_prompt``) or, for multi-pass strategies, ``analyze_media`` wholesale."""

    name = "base"
    version = "0"
    description = ""
    per_listing = False              # True = the engine reasons over the whole photo set (Atlas)

    def system_prompt(self):
        return VISION_SYSTEM

    def user_prompt(self):
        return ("Analyze this apartment photo. Return: the room_type; a rich grounded caption of "
                "exactly what is in the photo; a list of features (natural_light, condition, "
                "finishes like hardwood_floors/tile/exposed_brick, visible appliances like "
                "dishwasher/washer_dryer/stainless_fridge, outdoor_space, view_quality, layout) each "
                "with value + basis(observed|inferred) + confidence + the visual cue; any red_flags "
                "(dark/cramped/dated/damage/...) with their cue; and a subjective appeal score 0-100 "
                "with its cues. Omit anything you cannot see.")

    def analyze_media(self, provider, repo, media, model=None):
        """Analyze one image -> a normalized VisionResult. Single-pass by default."""
        path = _image_ref(media)
        if not path:
            return normalize_result(None, media.get("id"))
        raw = provider.complete_vision(
            repo, purpose=f"vision:{self.name}", image_paths=[path],
            system=self.system_prompt(), user_text=self.user_prompt(),
            schema=VISION_SCHEMA, listing_id=media.get("listing_id"), media_id=media.get("id"))
        return normalize_result(raw, media.get("id"))

    def rollup(self, per_image):
        """The listing-level profile of this engine's per-image results. The G10 engines roll up into
        the room-coverage profile; the G20 questionnaire engines override it with field proposals."""
        return aggregate(per_image)


@register
class BaselineVisionEngine(VisionEngine):
    """The honest single-pass control the tournament finalists must beat."""

    name = "vision_baseline_v1"
    version = "1"
    description = "Single-pass grounded captioner + features + appeal (the honest control)."


DEFAULT_ENGINE = "vision_baseline_v1"


# --------------------------------------------------------------------------- #
#  Orchestration: analyze a listing's gallery photos (cache-first) + aggregate #
# --------------------------------------------------------------------------- #
def _gallery_media(conn, listing_id, limit=None):
    # readable_gallery: a local file OR a CDN source_url — _image_ref reads either. Filtering on
    # local_path alone made freshly captured (CDN-only) photos invisible to vision entirely.
    sql = ("SELECT id, listing_id, local_path, source_url, position FROM listing_media "
           "WHERE listing_id=? AND " + store.readable_gallery() + " ORDER BY position, id")
    rows = conn.execute(sql, (listing_id,)).fetchall()
    rows = [dict(r) for r in rows]
    return rows[:limit] if limit else rows


def survivor_estimate(conn, k=8):
    """Cheap pre-run estimate (no decode): listings, total gallery photos, and post-cap-K
    survivor count (byte-dedup is rare, so min(n,K) is a good approximation for the confirm)."""
    counts = [r[0] for r in conn.execute(
        "SELECT COUNT(*) FROM listing_media WHERE " + store.readable_gallery() +
        " GROUP BY listing_id")]                     # SAME predicate as the run, or the estimate lies
    return {"listings": len(counts), "total_photos": sum(counts),
            "survivors": sum(min(n, k) for n in counts)}


def mine_library(repo, engine_name, model, k=8, cancel=None, progress=None, opts=None,
                 new_pass=None):
    """Analyze the WHOLE gallery library listing-by-listing through the cost-controlled
    pre-filter (soft cap-K, cache-first, resumable). A cancel stops between listings; each
    already-analyzed photo is skipped at zero cost, so a stopped run resumes cleanly.

    LIVE-REFRESH. The Human captures new listings WHILE this runs, so the listing list is
    re-queried at the top of EVERY pass instead of being snapshotted once. A listing captured
    mid-run is therefore picked up by the next pass rather than silently missed.

    Termination: stop when a full pass makes ZERO api calls — the library is drained AND nothing
    new arrived while we walked it. The test MUST be "no calls this pass", never "no photo lacks an
    analyzed row": the cap-K prefilter permanently drops the photos beyond K and those never get an
    analyzed row, so a pending-photo test could never reach zero (an infinite loop).

    ``new_pass(total)`` (optional) re-baselines the progress bar each pass, because the scope grows
    as captures land.

    A pass that makes calls but stores no NEW analyzed reading also ends the run (G20 review): a photo
    that fails every time (a dead CDN url, a rejected image) is retried each pass as a cache miss, so
    "no calls" alone never arrived and the mine billed that photo forever.
    """
    done = 0
    while True:
        conn = repo._conn()
        try:
            # RE-QUERIED each pass — this is what makes a mid-run capture visible.
            listing_ids = [r[0] for r in conn.execute(
                "SELECT DISTINCT listing_id FROM listing_media WHERE " + store.readable_gallery() +
                " ORDER BY listing_id")]             # readable = local file OR CDN url
            survivors = survivor_estimate(conn, k=k)["survivors"]
        finally:
            conn.close()

        if new_pass is not None:
            new_pass(survivors)                      # progress is per-pass, not cumulative

        calls = fresh = 0
        for lid in listing_ids:
            if cancel is not None and cancel.is_set():
                return done
            res = analyze_listing(repo, lid, engine_name=engine_name, model=model, prefilter_k=k,
                                  prefilter_opts=opts, cancel=cancel, progress=progress) or {}
            calls += res.get("calls_made", 0)
            fresh += res.get("fresh_analyzed", res.get("calls_made", 0))
            done += 1

        if calls == 0:                               # drained + nothing new landed -> finished
            return done
        if fresh == 0:                               # only failures were retried -> stop, do not loop
            return done


def analyze_listing(repo, listing_id, engine_name=None, model=None, use_cache=True, limit=None,
                    cancel=None, progress=None, prefilter_k=None, prefilter_opts=None, media_ids=None):
    """Analyze a listing's gallery photos with one engine (cache-first) and roll the
    per-image results into a listing visual profile. Returns
    ``{per_image, profile, calls_made, cached}``. Degrades to a no-op result set when
    no key/engine is available. Never wired to scoring (the boundary).

    ``cancel`` (a threading.Event) stops the run BETWEEN photos; ``progress`` (a
    ``bump(n)`` callable) advances the Lab progress bar — so a long run stays background,
    cancellable, and observable (G10 freeze fix). Cancelled-before photos are left
    un-analyzed (never cached as a stub), so a later run finishes them.

    ``media_ids`` (G20: the snapshot a confirmed paid read was confirmed for) is an allowlist of
    the gallery photos that may be SENT: a photo outside it is never read here (it waits for a later
    run), while a cached reading of it still counts at $0. None (the default) = every photo."""
    settings = repo.get_settings()
    engine = get_vision_engine(engine_name or DEFAULT_ENGINE)
    model = model or settings.get("vision_model") or DEFAULT_MODEL
    provider = get_vision_provider(settings, model=model)

    conn = repo._conn()
    try:
        media = _gallery_media(conn, listing_id, limit=limit)
        n_total = len(media)
        skipped = []
        if prefilter_k:                          # G12: cost-controlled pre-filter (soft cap-K)
            from . import prefilter as _pf

            entries = []
            for m in media:
                ch = _image_hash(m)
                sig = _pf.get_or_compute_phash(conn, ch, _image_ref(m))
                entries.append({"media_id": m["id"], "content_hash": ch, **sig})
            keep_ids, skipped = _pf.select(
                entries, k=int(prefilter_k),
                perceptual_dedup=bool((prefilter_opts or {}).get("perceptual")),
                low_info=bool((prefilter_opts or {}).get("low_info")))
            keep = set(keep_ids)
            media = [m for m in media if m["id"] in keep]

        hashes = {m["id"]: _image_hash(m) for m in media}
        cache = ({m["id"]: store.get_cached(conn, m["id"], engine.name, model, hashes[m["id"]])
                  for m in media} if use_cache else {})

        def _hit(mid):
            # Only a real ANALYZED result is a cache hit. A degraded / raw_only row (now more
            # reachable via the provider timeout) is a MISS, so a transient failure is retried
            # on the next Analyze instead of permanently poisoning the cache.
            c = cache.get(mid)
            return c if (c and c.get("parse_status") == "analyzed") else None

        todo = [m for m in media if not _hit(m["id"])]
        n_cached = len(media) - len(todo)
        if media_ids is not None:                # G20: never send a photo the run was not confirmed for
            allow = set(media_ids)
            todo = [m for m in todo if m["id"] in allow]
        calls = 0
        if progress is not None and n_cached:
            progress(n_cached)                   # count already-cached photos toward the bar

        fresh, attempted = {}, set()
        if todo and engine.per_listing:
            if cancel is None or not cancel.is_set():
                # Atlas: one batched analysis over the whole uncached set + re-checks
                batch = engine.analyze_media_batch(provider, repo, todo, model=model)
                calls += 1
                for m, res in zip(todo, batch):
                    fresh[m["id"]] = res
                    attempted.add(m["id"])
                if progress is not None:
                    progress(len(todo))
        elif todo:
            for m in todo:
                if cancel is not None and cancel.is_set():
                    break
                fresh[m["id"]] = engine.analyze_media(provider, repo, m, model=model)
                attempted.add(m["id"])
                calls += 1
                if progress is not None:
                    progress(1)

        per_image, fresh_analyzed = [], 0
        for m in media:
            res = _hit(m["id"])
            if res is None:
                if m["id"] not in attempted:
                    continue        # cancelled before this photo — leave it for a later run
                res = fresh.get(m["id"]) or {"media_id": m["id"], "parse_status": "raw_only",
                                             "features": [], "red_flags": [], "room_type": "", "caption": ""}
                res = store.write_vision(conn, m["id"], listing_id, engine.name, model,
                                         hashes[m["id"]], res, engine_version=engine.version) or res
                fresh_analyzed += res.get("parse_status") == "analyzed"
            per_image.append(res)

        profile = engine.rollup(per_image)
        # G12: honest "analyzed K of N" — a pre-filtered (thin) analysis is visible, and
        # every skip is recorded with its reason so "analyze remaining" can recover it.
        profile["analyzed_of_total"] = {"analyzed": len(per_image), "total": n_total,
                                        "skipped": skipped}
        if per_image:
            store.write_listing_profile(conn, listing_id, engine.name, profile)
        return {"per_image": per_image, "profile": profile, "calls_made": calls,
                "cached": n_cached, "fresh_analyzed": fresh_analyzed,
                "engine": engine.name, "model": model}
    finally:
        conn.close()


# The rooms a complete listing should ideally show; missing ones are honest gaps.
_EXPECTED_ROOMS = ("kitchen", "bathroom", "bedroom", "living_room")


def aggregate(per_image):
    """Roll per-image VisionResults into ONE listing visual profile with HONEST coverage
    gaps. Presentation only — never a score input (I5/boundary)."""
    analyzed = [r for r in per_image if r and r.get("parse_status") == "analyzed"]
    rooms = [r.get("room_type") for r in analyzed if r.get("room_type")]
    rooms_covered = sorted(set(rooms))
    gaps = [room for room in _EXPECTED_ROOMS if room not in rooms_covered]

    # best observed features (with photo provenance) + concerns (red flags)
    highlights, concerns = [], []
    for r in analyzed:
        mid = r.get("media_id")
        for f in r.get("features") or []:
            if f.get("basis") == "observed" and (f.get("confidence") or 0) >= 0.6:
                highlights.append({"name": f["name"], "value": f.get("value"),
                                   "cue": f.get("cue"), "media_id": mid, "room": r.get("room_type")})
        for rf in r.get("red_flags") or []:
            concerns.append({"name": rf["name"], "basis": rf.get("basis"),
                             "confidence": rf.get("confidence"), "cue": rf.get("cue"), "media_id": mid})

    appeals = [r["appeal"]["score"] for r in analyzed if r.get("appeal") and r["appeal"].get("score") is not None]
    agg_appeal = round(sum(appeals) / len(appeals), 1) if appeals else None

    return {
        "photo_count": len(per_image),
        "analyzed_count": len(analyzed),
        "rooms_covered": rooms_covered,
        "coverage_gaps": gaps,                       # honest "no bathroom photo" etc.
        "highlights": highlights[:12],
        "concerns": concerns[:12],
        "appeal": agg_appeal,                        # labelled subjective; NOT a ranking input
        "appeal_basis": "subjective visual estimate — not a ranking input (I5)",
    }


# Register the tournament finalists (imported last so the registry + base class exist).
from . import finalists  # noqa: E402,F401
from . import qa_engines  # noqa: E402,F401  (G20: the five questionnaire sub-methods)
