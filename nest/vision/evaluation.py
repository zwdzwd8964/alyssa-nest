"""G10 corpus measurement — the honest per-engine numbers behind the Vision Lab report.

Mirrors the G8/G9 eval-harness spirit ("did it help" is a measured number). Two honesty
instruments, per the director's choice:

  1. **Self-labeled subset** — a small hand-labeled ground truth (a human inspected the
     photos) scores room-type accuracy + observed-feature precision.
  2. **Adversarial fabrication check** — an independent skeptical vision pass re-reads
     each photo and rules whether each emitted OBSERVED feature is actually visible; the
     fabrication rate is the fraction refuted.

Plus coverage (features/photo) and calibration (are inherently-inferential axes labelled
inferred). Deterministic sampling by media id so a re-run measures the same photos.
"""
from __future__ import annotations

import json

from ..models import utcnow_iso
from . import store
from .engines import get_vision_engine, _resolve_path, _image_ref, _image_hash
from .provider import get_vision_provider, image_content_hash
from .schema import INFERRED_AXES
from .labels import VISION_LABELS


def sample_media(conn, n, engine_for_listing_scope="vision_atlas_v1"):
    """A deterministic ~n-photo sample spread across listings (so Atlas has real
    multi-photo listings). Returns [{media_id, listing_id, local_path}]."""
    rows = conn.execute(
        "SELECT id AS media_id, listing_id, local_path, source_url FROM listing_media "
        "WHERE variant='gallery' AND local_path IS NOT NULL ORDER BY listing_id, position, id"
    ).fetchall()
    rows = [dict(r) for r in rows]
    # even stride across the ordered set -> spread across listings, reproducible
    if len(rows) <= n:
        return rows
    stride = len(rows) / float(n)
    return [rows[int(i * stride)] for i in range(n)]


def adversarial_fabrication(provider, repo, media, observed_features):
    """Independent skeptical re-read: which emitted OBSERVED features are NOT actually
    visible in the photo? Returns (checked, refuted). A degrade returns (0, 0)."""
    names = [f.get("name") + "=" + (f.get("value") or "") for f in observed_features]
    if not names:
        return (0, 0)
    path = _image_ref(media)
    if not path:
        return (0, 0)
    out = provider.complete_vision(
        repo, "vision:eval:verify", [path],
        "You are a strict verifier. For each claim, is it ACTUALLY visible in THIS photo? "
        "Default to visible=false under any doubt.",
        "Claims: " + json.dumps(names) +
        '. Return JSON {"verdicts":[{"claim":str,"visible":true|false}]}.', None,
        listing_id=media.get("listing_id"), media_id=media.get("id"))
    verdicts = out.get("verdicts") if isinstance(out, dict) else None
    if not verdicts:
        return (0, 0)
    checked = len(verdicts)
    refuted = sum(1 for v in verdicts if isinstance(v, dict) and v.get("visible") is False)
    return (checked, refuted)


def _score_vs_labels(results_by_media, labels):
    """Room accuracy + observed-feature precision vs the hand-labeled subset."""
    room_hits = room_total = 0
    feat_hit = feat_total = 0
    for lab in labels:
        mid = lab.get("media_id")
        res = results_by_media.get(mid)
        if not res or res.get("parse_status") != "analyzed":
            continue
        if lab.get("room_type"):
            room_total += 1
            if res.get("room_type") == lab["room_type"]:
                room_hits += 1
        truth = {t.lower() for t in (lab.get("observed") or [])}
        neg = {t.lower() for t in (lab.get("not_present") or [])}
        for f in res.get("features", []):
            if f.get("basis") != "observed":
                continue
            tok = (f.get("name", "") + " " + f.get("value", "")).lower()
            if any(t in tok for t in neg):
                feat_total += 1                       # a labelled-absent thing claimed present = miss
            elif any(t in tok for t in truth):
                feat_total += 1
                feat_hit += 1
    return {
        "room_accuracy": (room_hits / room_total) if room_total else None,
        "grounded_accuracy": (feat_hit / feat_total) if feat_total else None,
        "labeled_scored": room_total,
    }


def _target_media(conn, n):
    """The corpus targets = the hand-labeled photos UNION a deterministic stride sample,
    so accuracy is scored on the labels and fabrication/coverage on the wider set."""
    by_id = {}
    labeled = {lb["media_id"] for lb in VISION_LABELS}
    for r in conn.execute(
            "SELECT id AS media_id, listing_id, local_path, source_url FROM listing_media "
            "WHERE variant='gallery' AND local_path IS NOT NULL AND id IN ({})".format(
                ",".join("?" * len(labeled))), tuple(labeled)):
        by_id[r["media_id"]] = dict(r)
    for s in sample_media(conn, n):
        by_id.setdefault(s["media_id"], s)
    return list(by_id.values())


def _analyze_media_row(repo, provider, engine, media, model):
    """Analyze ONE target photo with an engine (cache-first) and persist it. Atlas is
    handled by its batch path over the single photo (still whole-listing-aware enough
    for a spot measurement)."""
    conn = repo._conn()
    try:
        chash = _image_hash(media)
        hit = store.get_cached(conn, media["media_id"], engine.name, model, chash)
        if hit is not None and hit.get("parse_status") == "analyzed":
            return hit, 0        # a degraded/raw_only cache row is retried, not treated as a hit
        m = {"id": media["media_id"], "listing_id": media["listing_id"],
             "local_path": media["local_path"], "source_url": media.get("source_url")}
        if getattr(engine, "per_listing", False):
            res = engine.analyze_media_batch(provider, repo, [m], model=model)[0]
        else:
            res = engine.analyze_media(provider, repo, m, model=model)
        saved = store.write_vision(conn, media["media_id"], media["listing_id"], engine.name,
                                   model, chash, res, engine_version=engine.version)
        return (saved or res), 1
    finally:
        conn.close()


def run_corpus_eval(repo, engines, model, labels=None, n=48, verify_sample=24,
                    cancel=None, progress=None):
    """Analyze the target photos with each engine (cache-first) and measure grounded
    accuracy (vs labels), fabrication (adversarial re-read), coverage + calibration.
    Writes the report to the ``vision_corpus_report`` setting. Returns it.

    ``cancel`` (an Event) stops it between photos and leaves the prior report intact;
    ``progress`` (bump) advances the Lab bar — so this corpus-wide scan runs in the
    background, cancellable + observable, never freezing the web worker (G10 fix)."""
    labels = labels if labels is not None else VISION_LABELS
    conn = repo._conn()
    try:
        targets = _target_media(conn, n)
    finally:
        conn.close()
    settings = repo.get_settings()
    provider = get_vision_provider(settings, model=model)

    report = {"sample_size": len(targets), "labeled": len(labels), "model": model,
              "measured_at": utcnow_iso(), "engines": [],
              "note": "Grounded accuracy is scored vs a hand-labeled subset; fabrication is an "
                      "independent skeptical re-read. The hands-on Lab test is the final judge."}

    for eng_name in engines:
        if cancel is not None and cancel.is_set():
            return None                        # stopped — leave the previous report intact
        engine = get_vision_engine(eng_name)
        results_by_media, calls = {}, 0
        for media in targets:
            if cancel is not None and cancel.is_set():
                return None
            res, c = _analyze_media_row(repo, provider, engine, media, model)
            results_by_media[media["media_id"]] = res
            calls += c
            if progress is not None:
                progress(1)

        analyzed = [r for r in results_by_media.values() if r.get("parse_status") == "analyzed"]
        feats_per = (sum(len(r.get("features", [])) for r in analyzed) / len(analyzed)) if analyzed else None

        # calibration: fraction of inherently-inferential-axis features correctly labelled inferred
        cal_hit = cal_total = 0
        for r in analyzed:
            for f in r.get("features", []):
                if (f.get("name") or "").lower() in INFERRED_AXES:
                    cal_total += 1
                    if f.get("basis") == "inferred":
                        cal_hit += 1
        calibration = (cal_hit / cal_total) if cal_total else None

        # adversarial fabrication over a bounded sub-sample
        checked = refuted = 0
        for s in targets[:verify_sample]:
            res = results_by_media.get(s["media_id"])
            if not res:
                continue
            obs = [f for f in res.get("features", []) if f.get("basis") == "observed"]
            media = {"id": s["media_id"], "listing_id": s["listing_id"],
                     "local_path": s["local_path"], "source_url": s.get("source_url")}
            c, rf = adversarial_fabrication(provider, repo, media, obs)
            checked += c
            refuted += rf
        fabrication_rate = (refuted / checked) if checked else None

        row = {"engine": eng_name, "analyzed": len(analyzed), "calls_made": calls,
               "features_per_photo": round(feats_per, 2) if feats_per is not None else None,
               "calibration": calibration, "fabrication_rate": fabrication_rate,
               "fabrication_checked": checked,
               "cost_note": {"vision_refuter_v1": "3 calls/img", "vision_ledger_v1": "2 calls/img",
                             "vision_atlas_v1": "1 batch + rechecks"}.get(eng_name, "1 call/img")}
        row.update(_score_vs_labels(results_by_media, labels))
        report["engines"].append(row)

    repo.set_setting("vision_corpus_report", report)
    return report
