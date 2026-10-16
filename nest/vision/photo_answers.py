"""G20 §3.2 — the photo-answer step: from the survivor's stored readings to the six fields.

Reading a photo costs money; applying what was read does not. This module only READS ``media_vision``
(the survivor's newest analyzed reading of each photo in the listing's readable gallery), pools the
answers with ``answers.aggregate`` and hands them to ``data_foundation.apply_photo_evidence`` inside
one ``BEGIN IMMEDIATE`` transaction, then rescores that listing. The apply step never calls a
provider: the paid reading is ``engines.analyze_listing`` (which writes no field), run by the maker
beforehand — or by ``read_and_apply``, the maker's confirmed job, which reads and then applies.

One pooling rule for every apply (the $0 Apply and the apply after a paid Read): per photo, the
NEWEST analyzed reading at the survivor's CURRENT engine version, whichever model made it. The record
names the model of the readings it pooled (several models: their names, sorted, joined by ", ").

What a version bump does today (G20 review; no bump is planned): only current-version readings are
pooled, so a listing whose photos were read ONLY by an older version is left untouched by Apply — the
fields those readings filled keep their values (and still count; their provenance names the older
version) until a person rejects them. Read does not refresh them either: the reading cache
(``store.get_cached``) ignores the version, so it reuses the older readings instead of re-reading. A
listing with SOME current-version readings is applied from those alone, so a value only an older
reading supported is retracted there. Bumping the survivor's version therefore needs a re-read
migration first (a version-aware cache); none exists yet.

The maker's page (``/develop/photo-answers``): ``estimate`` counts what a paid read would still send
(DB only, $0) and prices it as an ESTIMATE; ``read_and_apply`` is the confirmed background job, one
listing at a time, stopping between listings on cancel.
"""
from __future__ import annotations

import json

from .. import data_foundation as _df
from ..enrichment import photo_evidence as _pe
from . import store
from .answers import aggregate
from .engines import _gallery_media, analyze_listing, get_vision_engine

SURVIVOR = "vision_qa_refute_v1"            # D18, the Human's pick (2026-10-16)
# O4: the model the survivor was measured on in the tournament (D18). A run may pick another
# supported model; its readings are then that model's own (the reading cache is per model).
READ_MODEL = "gpt-5-mini"
# Image calls per photo still to read (an ESTIMATE, as in scripts/g20_tournament.py): the survivor
# proposes, then re-checks every unit-room and common-area photo. The real bill is in api_usage.
CALLS_PER_PHOTO = {SURVIVOR: 1.9}
FALLBACK_USD_PER_IMAGE_CALL = 0.0044        # the local ledger's gpt-5-mini average, 2026-10-16


def readings(conn, listing_id, engine=SURVIVOR, model=None):
    """``(per_image, mv_ids, read_at, model)`` — the newest analyzed reading of each photo in the
    listing's readable gallery for ``engine`` at its current version, across models (or of ``model``
    alone, when given): the results ``aggregate`` takes, {media_id: media_vision id}, the newest
    reading's time and the model of those readings — one name, or the sorted names joined by ", "
    when they mix models (None only when there is no reading). "Newest" is by the reading's time
    (a retried failure keeps its row id, so the highest id is not always the newest reading)."""
    version = str(get_vision_engine(engine).version)
    sql = ("SELECT * FROM media_vision WHERE media_id = ? AND listing_id = ? AND engine = ? "
           "AND engine_version = ? AND parse_status = 'analyzed'")
    args = [engine, version]
    if model:
        sql += " AND model = ?"
        args.append(model)
    sql += " ORDER BY COALESCE(analyzed_at, created_at, '') DESC, id DESC LIMIT 1"
    per_image, mv_ids, times, models = [], {}, [], set()
    for m in _gallery_media(conn, listing_id):
        row = conn.execute(sql, [m["id"], listing_id] + args).fetchone()
        if row is None:
            continue
        res = store.row_to_result(row)
        per_image.append(res)
        mv_ids[row["media_id"]] = row["id"]
        times.append(row["analyzed_at"] or row["created_at"] or "")
        if row["model"]:
            models.add(str(row["model"]))
    return per_image, mv_ids, (max(times) if times else None), (", ".join(sorted(models)) or None)


def apply_listing(repo, listing_id, engine=SURVIVOR, model=None, *, rescore=True, log=True) -> dict:
    """Pool ONE listing's stored readings and apply them to its fields ($0). ``model`` None (what
    every maker path passes) pools the newest current-version reading of each photo across models —
    the module's one pooling rule. A listing with no current-version reading of this engine is left
    alone (its record, if any, and the fields it filled are not touched — see the module docstring).
    Never raises on a missing listing; returns the writer's report plus ``{photos, skipped}``."""
    conn = repo._conn()
    try:
        per_image, mv_ids, read_at, used_model = readings(conn, listing_id, engine, model)
        if not per_image:
            return {"listing_id": listing_id, "changes": {}, "conflicts_new": [], "held_new": [],
                    "wrote": False, "photos": 0, "skipped": "no reading"}
        rollup = aggregate(per_image)
        conn.execute("BEGIN IMMEDIATE")
        try:
            rep = _df.apply_photo_evidence(conn, listing_id, rollup, engine=engine, model=used_model or model,
                                           engine_version=str(get_vision_engine(engine).version),
                                           mv_ids=mv_ids, read_at=read_at, log=log)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    finally:
        conn.close()
    rep.update(photos=len(per_image), skipped=None, rescore_error=None)
    if rescore and rep["wrote"]:
        from .. import services                 # lazy: services imports the vision package
        try:
            services.score_and_store(repo, repo.get_listing(listing_id), log=False)
        except Exception as exc:
            # The fields ARE written (committed above); only the stored score is behind. Say so apart
            # from an apply failure, and queue a full rescore for the next start (G18's flag).
            rep["rescore_error"] = f"{type(exc).__name__}: {exc}"[:200]
            try:
                repo.set_setting(_df.G18_RESCORE_PENDING, True)
            except Exception:
                pass
    return rep


def listings_with_readings(conn, engine=SURVIVOR) -> list:
    """Listing ids that hold at least one analyzed reading of ``engine`` at its current version."""
    version = str(get_vision_engine(engine).version)
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT listing_id FROM media_vision WHERE engine = ? AND engine_version = ? "
        "AND parse_status = 'analyzed' ORDER BY listing_id", (engine, version))]


def apply_all(repo, listing_ids=None, engine=SURVIVOR, model=None, cancel=None, progress=None) -> dict:
    """Apply every listing that has readings (or ``listing_ids``) at $0. ``cancel`` stops between
    listings. Returns ``{listings, wrote, changed_fields, held, disputes, errors}``."""
    if listing_ids is None:
        conn = repo._conn()
        try:
            listing_ids = listings_with_readings(conn, engine)
        finally:
            conn.close()
    out = {"listings": 0, "wrote": 0, "changed_fields": 0, "held": 0, "disputes": 0, "errors": []}
    for lid in listing_ids:
        if cancel is not None and cancel.is_set():
            break
        try:
            rep = apply_listing(repo, lid, engine, model)
        except Exception as exc:                 # one bad listing never stops the pass
            out["errors"].append({"listing_id": lid, "error": f"{type(exc).__name__}: {exc}"[:200]})
            continue
        finally:
            if progress is not None:
                progress(1)
        out["listings"] += 1
        out["wrote"] += bool(rep.get("wrote"))
        out["changed_fields"] += len(rep.get("changes") or {})
        out["held"] += len(rep.get("held_new") or [])
        out["disputes"] += len(rep.get("conflicts_new") or [])
        if rep.get("rescore_error"):
            out.setdefault("rescore_failed", []).append({"listing_id": lid, "error": rep["rescore_error"]})
    return out


def summary(conn, engine=SURVIVOR) -> dict:
    """Counts for the maker page: listings with a photo record, fields per status, and
    ``older_version`` — listings whose record was made by an older version of ``engine`` (Apply
    leaves those as they are when no current-version reading exists: see the module docstring)."""
    version = str(get_vision_engine(engine).version)
    out = {"listings": 0, "older_version": 0, **{s: 0 for s in _pe.STATUSES}}
    for (raw,) in conn.execute("SELECT attributes FROM listings WHERE attributes LIKE '%photo_evidence%'"):
        try:
            attrs = json.loads(raw or "{}")
        except (TypeError, ValueError):
            continue
        st = _pe.status(attrs) if isinstance(attrs, dict) and _pe.record(attrs) else None
        if st is None:
            continue
        out["listings"] += 1
        rec = _pe.record(attrs)
        if rec.get("engine") == engine and rec.get("engine_version") not in (None, "") \
                and str(rec.get("engine_version")) != version:
            out["older_version"] += 1
        for v in st.values():
            out[v] += 1
    return out


# --------------------------------------------------------------------------- #
#  The maker's run: what is still unread, what reading it would cost, the job  #
# --------------------------------------------------------------------------- #
def usd_per_image_call(conn, model) -> tuple:
    """(USD per image call, how it was priced) — an ESTIMATE: this model's own ledger average
    (``api_usage``, step ``vision-analyze``), else the gpt-5-mini fallback scaled by the pricing
    table's input-price ratio. Reads the ledger only."""
    row = conn.execute("SELECT SUM(estimated_cost), SUM(images) FROM api_usage WHERE step = 'vision-analyze' "
                       "AND model = ? AND images > 0", (model,)).fetchone()
    if row and row[1]:
        return float(row[0] or 0.0) / float(row[1]), "this model's ledger average"
    if model == READ_MODEL:
        return FALLBACK_USD_PER_IMAGE_CALL, "no ledger data here yet: the %s average measured locally" % READ_MODEL
    from ..costs import PRICING
    table = PRICING["openai"]
    ratio = (table.get(model) or table["_default"])["in_per_1k"] / table[READ_MODEL]["in_per_1k"]
    return (FALLBACK_USD_PER_IMAGE_CALL * ratio,
            "no ledger data for %s: the %s average x%.1f (the price table's ratio)" % (model, READ_MODEL, ratio))


def _photo_states(conn, engine, model):
    """[(listing_id, media_id, state)] for every readable gallery photo of a listing in this dataset:
    ``current`` (an analyzed reading by ``engine`` at its current version with ``model``), ``stale``
    (analyzed only by an older version: the reading cache reuses it, so Read does not re-read it, and
    Apply does not pool it — but a field it filled earlier keeps its value) or ``unread`` (no analyzed
    reading with ``model`` at all — what a read would send and bill)."""
    version = str(get_vision_engine(engine).version)
    rows = conn.execute(
        "SELECT m.listing_id, m.id, "
        "EXISTS(SELECT 1 FROM media_vision v WHERE v.media_id = m.id AND v.listing_id = m.listing_id "
        "       AND v.engine = ? AND v.model = ? AND v.engine_version = ? AND v.parse_status = 'analyzed'), "
        "EXISTS(SELECT 1 FROM media_vision v WHERE v.media_id = m.id "
        "       AND v.engine = ? AND v.model = ? AND v.parse_status = 'analyzed') "
        "FROM listing_media m JOIN listings l ON l.id = m.listing_id "
        "WHERE " + store.readable_gallery("m") + " ORDER BY m.listing_id, m.position, m.id",
        (engine, model, version, engine, model)).fetchall()
    return [(r[0], r[1], "current" if r[2] else ("stale" if r[3] else "unread")) for r in rows]


def unread_plan(conn, engine=SURVIVOR, model=None) -> dict:
    """{listing_id: [media_id, ...]} — every readable gallery photo ``engine`` has not read with
    ``model`` (None = ``READ_MODEL``), per listing in ascending order. A confirmed paid read is
    bounded by this snapshot, taken when it is confirmed: a photo that lands later waits for the next
    confirmed run."""
    plan = {}
    for lid, mid, st in _photo_states(conn, engine, model or READ_MODEL):
        if st == "unread":
            plan.setdefault(lid, []).append(mid)
    return {lid: plan[lid] for lid in sorted(plan)}


def unread_listings(conn, engine=SURVIVOR, model=None) -> list:
    """Listing ids (ascending) with at least one readable gallery photo ``engine`` has not read
    with ``model`` — the listings a paid read would visit."""
    return list(unread_plan(conn, engine, model))


def estimate(conn, engine=SURVIVOR, model=None) -> dict:
    """What reading the rest of this dataset's photos would send, and its ESTIMATED cost. DB only
    ($0, no provider call). ``model`` None = ``READ_MODEL``.

    ``{engine, version, model, listings, photos, read, read_listings, unread, unread_listings,
    stale, stale_listings, calls_per_photo, per_call, priced, usd}`` — ``listings`` / ``photos``: the
    readable gallery; ``read``: photos with a current reading; ``unread``: photos a read would send;
    ``stale``: photos read only by an older version (Read reuses those readings from the cache and
    does not re-read them; Apply does not pool them, but a field they already filled keeps its
    value and still counts)."""
    model = model or READ_MODEL
    states = _photo_states(conn, engine, model)
    per_call, priced = usd_per_image_call(conn, model)
    calls = CALLS_PER_PHOTO.get(engine, 2.0)
    unread = sum(1 for *_x, st in states if st == "unread")
    return {
        "engine": engine, "version": str(get_vision_engine(engine).version), "model": model,
        "listings": len({lid for lid, _m, _s in states}), "photos": len(states),
        "read": sum(1 for *_x, st in states if st == "current"),
        "read_listings": len({lid for lid, _m, st in states if st == "current"}),
        "unread": unread, "unread_listings": len({lid for lid, _m, st in states if st == "unread"}),
        "stale": sum(1 for *_x, st in states if st == "stale"),
        "stale_listings": len({lid for lid, _m, st in states if st == "stale"}),
        "calls_per_photo": calls, "per_call": round(per_call, 5), "priced": priced,
        "usd": round(unread * calls * per_call, 2),
    }


def read_and_apply(repo, listing_ids, model, cancel=None, progress=None, engine=SURVIVOR) -> dict:
    """The maker's confirmed PAID run: per listing, read its unread gallery photos with ``engine``
    (``analyze_listing``: cache-first, every call logged at send time and ledgered) and then apply
    what the photos answer ($0, ``apply_listing`` under the module's one pooling rule, which rescores
    a listing it changed). ``listing_ids`` is either a list of ids, or — what the maker's route
    passes — the ``unread_plan`` snapshot {listing_id: [media_id, ...]} taken when the run was
    confirmed: then only those photos may be sent (a photo that arrived since waits for the next
    confirmed run; cached readings of the other photos still count, at $0). ``cancel`` stops between
    listings (and between photos inside ``analyze_listing``; what was read is applied, never lost).
    ``progress`` advances once per listing. The caller checks that a vision key is configured:
    without one the provider sends nothing. One bad listing never stops the run.
    Returns ``{listings, calls, fresh, wrote, changed_fields, held, disputes, errors, stopped}``
    (``calls``: photos sent; ``errors``: [{listing_id, error}])."""
    plan = listing_ids if isinstance(listing_ids, dict) else None
    out = {"listings": 0, "calls": 0, "fresh": 0, "wrote": 0, "changed_fields": 0, "held": 0,
           "disputes": 0, "errors": [], "stopped": False}
    for lid in (list(plan) if plan is not None else listing_ids):
        if cancel is not None and cancel.is_set():
            out["stopped"] = True
            break
        try:
            allow = None if plan is None else list(plan.get(lid) or [])
            res = analyze_listing(repo, lid, engine_name=engine, model=model, cancel=cancel,
                                  media_ids=allow) or {}
            out["calls"] += int(res.get("calls_made") or 0)
            out["fresh"] += int(res.get("fresh_analyzed") or 0)
            rep = apply_listing(repo, lid, engine)      # one pooling rule, across models (G20 review)
        except Exception as exc:                 # one bad listing never stops the run
            out["errors"].append({"listing_id": lid, "error": f"{type(exc).__name__}: {exc}"[:200]})
            continue
        finally:
            if progress is not None:
                progress(1)
        out["listings"] += 1
        out["wrote"] += bool(rep.get("wrote"))
        out["changed_fields"] += len(rep.get("changes") or {})
        out["held"] += len(rep.get("held_new") or [])
        out["disputes"] += len(rep.get("conflicts_new") or [])
        if rep.get("rescore_error"):
            out.setdefault("rescore_failed", []).append({"listing_id": lid, "error": rep["rescore_error"]})
    if cancel is not None and cancel.is_set():
        out["stopped"] = True
    return out


def run_note(out, *, read=False) -> tuple:
    """(summary, error) of an ``apply_all`` / ``read_and_apply`` report, for the job runner's
    ``jobs.note``: what the run did in counts, and — when some listings failed — how many and the
    first failure (None when none failed)."""
    errors = [e for e in (out.get("errors") or []) if isinstance(e, dict)]
    parts = []
    if read:
        parts.append("%d photo(s) sent" % int(out.get("calls") or 0))
        parts.append("%d new reading(s)" % int(out.get("fresh") or 0))
    parts.append("%d listing(s) applied" % int(out.get("listings") or 0))
    parts.append("%d changed (%d field(s))" % (int(out.get("wrote") or 0), int(out.get("changed_fields") or 0)))
    parts.append("%d newly held for approval" % int(out.get("held") or 0))
    parts.append("%d new dispute(s)" % int(out.get("disputes") or 0))
    if out.get("stopped"):
        parts.append("stopped before the end")
    text = " · ".join(parts)
    stale = [e for e in (out.get("rescore_failed") or []) if isinstance(e, dict)]
    msgs = []
    if errors:
        tried = int(out.get("listings") or 0) + len(errors)
        first = errors[0]
        msg = "%d of %d listing(s) failed — first: #%s %s" % (len(errors), tried, first.get("listing_id"),
                                                             first.get("error") or "an unknown error")
        if read:
            msg += ". What was read is stored; 'Apply stored readings' ($0) retries applying it."
        msgs.append(msg)
    if stale:
        msgs.append("%d listing(s) were changed but their score could not be refreshed — first: #%s %s. "
                    "The fields are saved; every score is recomputed at the next start."
                    % (len(stale), stale[0].get("listing_id"), stale[0].get("error") or "an unknown error"))
    return text, (" ".join(msgs) or None)
