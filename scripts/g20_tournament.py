"""G20 §3.11 — run and score the photo-reading tournament on a SCRATCH COPY of the database.

USAGE
-----
    python -I scripts/g20_tournament.py prepare  --source data/nest.db --db data_test/g20/pilot.db
    python -I scripts/g20_tournament.py estimate --db data_test/g20/pilot.db --pilot data_test/g20/pilot_listings.json
    python scripts/g20_tournament.py    run      --db data_test/g20/pilot.db --pilot data_test/g20/pilot_listings.json \\
                                                 --media-root . --confirm        # SPENDS; needs NEST_OPENAI_API_KEY
                                                 # (no -I: it would hide a user-site openai package)
    python -I scripts/g20_tournament.py report   --db data_test/g20/pilot.db --pilot data_test/g20/pilot_listings.json \\
                                                 --gold data_test/g20/gold_labels.jsonl --focus data_test/g20/gold_context.jsonl

``prepare`` copies the source database through SQLite's backup API (the source is opened read-only, so a
running Nest is never disturbed). Every other command works on ``--db`` only, through ``db.pinned``:
the photo readings, the ``outbound_vision`` log lines and the ``api_usage`` ledger all land in the
scratch copy, never in Alyssa's database. ``run`` refuses a ``--db`` inside a ``data/`` directory.

``run`` without ``--confirm`` only prints the estimate. It is cache-first (a photo already read by an
engine with the same model is free) and resumable; Ctrl+C stops after the photo in flight, which is stored. Images are read from
the local archive under ``--media-root`` (the folder the stored ``data/media/...`` paths are relative to),
else from the CDN url.
"""
import argparse
import contextvars
import json
import os
import sqlite3
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEFAULT_MODEL = "gpt-5-mini"
FALLBACK_USD_PER_IMAGE_CALL = 0.0044            # the local ledger's average, 2026-10-16 (an estimate)
# Image calls per photo, by design (§3.11). Estimates: the real bill is read back from api_usage.
# Image calls per photo still to read. The refute entrant re-checks every unit-room and common-area
# photo; the Ledger entrant asks the photo whatever the text cannot settle (in practice nearly every
# photo) and adds one text call per photo. The whole-listing entrant is priced per listing instead: one
# call carrying the listing's WHOLE gallery (a retry re-sends it all) plus a check per photo read.
CALLS_PER_PHOTO = {"vision_qa_single_v1": 1.0, "vision_qa_triage_v1": 2.0, "vision_qa_refute_v1": 1.9,
                   "vision_qa_ledger_v1": 1.0}
LISTING_ENGINE, LISTING_CHECKS_PER_PHOTO = "vision_qa_listing_v1", 0.9
TEXT_USD_PER_PHOTO = {"vision_qa_ledger_v1": 0.001}   # one text call over the evidence (an estimate)


def _pilot(path):
    return [int(x) for x in json.loads(Path(path).read_text(encoding="utf-8"))["listings"]]


def _refuse_live(db_path):
    parts = [p.lower() for p in Path(db_path).resolve().parts]
    if "data" in parts[:-1]:
        raise SystemExit("refusing: %s is inside a data/ directory - use a scratch copy (prepare)" % db_path)


def cmd_prepare(a):
    _refuse_live(a.db)
    source = Path(a.source).resolve()
    if not source.is_file():
        raise SystemExit("no source database at %s" % source)
    if Path(a.db).exists():
        raise SystemExit("refusing to overwrite %s - delete it yourself if you mean to start over" % a.db)
    Path(a.db).parent.mkdir(parents=True, exist_ok=True)
    ok, n = "not run", 0
    try:
        # as_uri() percent-encodes the path: a '#' or '?' in it can no longer cut the URI short.
        src = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
        dst = sqlite3.connect(a.db)
        try:
            src.backup(dst)
            ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
            n = dst.execute("SELECT COUNT(*) FROM listings").fetchone()[0]
        finally:
            src.close()
            dst.close()
    except sqlite3.Error as exc:
        ok = "error: %s" % exc
    if ok != "ok" or n == 0:
        Path(a.db).unlink(missing_ok=True)          # never leave a half-made copy that blocks the next try
        raise SystemExit("the copy is not usable (integrity_check: %s, listings: %d) - nothing kept" % (ok, n))
    print("copied %s -> %s (integrity_check: ok, %d listings)" % (source, a.db, n))


def _require_db(path):
    if not Path(path).is_file():
        raise SystemExit("no database at %s - run prepare first" % path)


def _stale_versions(conn, engines):
    """Readings in this database made by an OLDER version of an entrant: the cache would reuse them."""
    from nest.vision.engines import get_vision_engine
    stale = {}
    for e in engines:
        v = str(get_vision_engine(e).version)
        n = conn.execute("SELECT COUNT(*) FROM media_vision WHERE engine=? AND engine_version<>?", (e, v)).fetchone()[0]
        if n:
            stale[e] = n
    return stale


def _usd_per_image_call(conn, model):
    """(USD per image call, how it was priced): this model's own ledger average, else the gpt-5-mini
    fallback scaled by the pricing table's input-price ratio."""
    row = conn.execute("SELECT SUM(estimated_cost), SUM(images) FROM api_usage WHERE step='vision-analyze' "
                       "AND model=? AND images>0", (model,)).fetchone()
    if row and row[1]:
        return row[0] / row[1], "this model's ledger average"
    from nest.costs import PRICING
    table = PRICING.get("openai", PRICING)
    ratio = table[model]["in_per_1k"] / table[DEFAULT_MODEL]["in_per_1k"]
    return FALLBACK_USD_PER_IMAGE_CALL * ratio, "no ledger data for %s: the %s fallback x%.1f" % (model, DEFAULT_MODEL, ratio)


def _plan(engines, listings, model):
    from nest import db
    from nest.vision import store
    from nest.vision.engines import _gallery_media, _image_hash

    conn = db.connect()
    try:
        per_call, priced = _usd_per_image_call(conn, model)
        rows, total = [], 0.0
        for e in engines:
            photos = todo = images = 0
            for lid in listings:
                gallery = _gallery_media(conn, lid)
                pending = 0
                for m in gallery:
                    c = store.get_cached(conn, m["id"], e, model, _image_hash(m))
                    pending += not (c and c.get("parse_status") == "analyzed")
                photos += len(gallery)
                todo += pending
                if e == LISTING_ENGINE and pending:
                    images += len(gallery)            # the whole gallery goes with any photo still to read
            if e == LISTING_ENGINE:
                usd = (images + todo * LISTING_CHECKS_PER_PHOTO) * per_call
            else:
                usd = todo * CALLS_PER_PHOTO.get(e, 1.0) * per_call + todo * TEXT_USD_PER_PHOTO.get(e, 0.0)
            total += usd
            rows.append((e, photos, todo, usd))
    finally:
        conn.close()
    return rows, total, per_call, priced


def _check(a):
    """Refuse an unknown entrant or model: get_vision_engine() falls back to the G10 baseline on a typo,
    which would spend on the wrong engine."""
    from nest.vision.engines import questionnaire_engines
    from nest.vision.provider import SUPPORTED_MODELS
    bad = [e for e in (a.engines or []) if e not in questionnaire_engines()]
    if bad:
        raise SystemExit("unknown entrant(s) %s - choose from %s" % (bad, questionnaire_engines()))
    if a.model not in SUPPORTED_MODELS:
        raise SystemExit("unknown model %s - choose from %s" % (a.model, SUPPORTED_MODELS))


def cmd_estimate(a):
    from nest import db
    _check(a)
    _require_db(a.db)
    engines = a.engines or _default_engines()
    with db.pinned(a.db):
        conn = db.connect()
        try:
            stale = _stale_versions(conn, engines)
        finally:
            conn.close()
        if stale:
            raise SystemExit("this database holds readings by older versions of %s - the cache would reuse "
                             "them; start from a fresh copy (prepare)" % stale)
        rows, total, per_call, priced = _plan(engines, _pilot(a.pilot), a.model)
    print("model %s | %.4f USD per image call (estimate; %s)" % (a.model, per_call, priced))
    for e, photos, todo, usd in rows:
        print("  %-24s photos %4d | to read %4d | ~$%.2f" % (e, photos, todo, usd))
    print("  total ~$%.2f (an estimate; the real bill is in api_usage after the run)" % total)
    return total


def _default_engines():
    from nest.vision.qa_engines import QA_ENGINES
    return list(QA_ENGINES)


def cmd_run(a):
    from nest import db
    from nest.repository import Repository
    from nest.vision import analyze_listing
    from nest.vision.provider import available_vision

    _refuse_live(a.db)
    total = cmd_estimate(a)
    if not a.confirm:
        print("\nnothing sent - add --confirm to spend ~$%.2f" % total)
        return
    if not available_vision({}):
        raise SystemExit("no NEST_OPENAI_API_KEY in the environment - nothing sent")
    import importlib.util
    if importlib.util.find_spec("openai") is None:
        # The provider swallows its own errors (graceful degrade), so a missing package would store every
        # photo as raw_only. `python -I` drops the user site-packages, where openai may live: run without -I.
        raise SystemExit("the openai package is not importable here (run without -I?) - nothing sent")
    db_path = Path(a.db).resolve()               # resolve BEFORE the chdir below
    engines = a.engines or _default_engines()
    listings = _pilot(a.pilot)
    os.chdir(a.media_root)                       # stored local paths are relative to the archive root
    with db.pinned(db_path):
        repo = Repository()
        cancel = threading.Event()
        for e in engines:
            calls = 0
            for i, lid in enumerate(listings, 1):
                out = _analyze_interruptibly(analyze_listing, repo, lid, e, a.model, cancel)
                calls += (out or {}).get("calls_made", 0)
                print("  %-24s %2d/%d listing %d | %d read | %d cached" % (
                    e, i, len(listings), lid, len((out or {}).get("per_image") or []), (out or {}).get("cached", 0)))
                if cancel.is_set():
                    print("stopped after the photo in flight - every paid reading is stored; a re-run resumes")
                    return
            print("%s done (%d top-level calls)" % (e, calls))


def _analyze_interruptibly(analyze_listing, repo, lid, engine, model, cancel):
    """Run one listing in a worker thread. Ctrl+C sets ``cancel``: analyze_listing stops BETWEEN photos,
    so the call in flight finishes and its paid reading is stored (a KeyboardInterrupt inside the call
    would have thrown it away)."""
    box = {}

    def work():
        box["out"] = analyze_listing(repo, lid, engine_name=engine, model=model, prefilter_k=None, cancel=cancel)

    # db.pinned() is a ContextVar, and a new thread starts with an EMPTY context: without copying it the
    # worker connects to the default database, finds no photos and reads nothing (caught by the v2 pilot
    # at $0: every listing showed "0 read").
    t = threading.Thread(target=contextvars.copy_context().run, args=(work,), daemon=True)
    t.start()
    while t.is_alive():
        try:
            t.join(0.5)
        except KeyboardInterrupt:
            cancel.set()
            print("stopping after the photo in flight...")
    return box.get("out")


def cmd_report(a):
    from nest import db
    from nest.vision import qa_eval

    from nest.vision.engines import get_vision_engine

    _check(a)
    _require_db(a.db)
    gold = qa_eval.load_gold(a.gold)
    if not gold:
        raise SystemExit("no gold labels at %s - nothing to score against" % a.gold)
    focus = set()
    if a.focus:
        if not Path(a.focus).is_file():
            raise SystemExit("no focus file at %s" % a.focus)
        focus = {int(r["media_id"]) for r in qa_eval.load_jsonl(a.focus) if r.get("bucket") == "laundry_disagreement"}
    engines = a.engines or _default_engines()
    versions = {e: str(get_vision_engine(e).version) for e in engines}
    with db.pinned(a.db):
        conn = db.connect()
        try:
            rows = qa_eval.tournament_table(conn, engines, gold, _pilot(a.pilot), focus=focus, model=a.model,
                                            versions=versions)
        finally:
            conn.close()
    md = qa_eval.render_markdown(rows)
    print(md)
    if a.out:
        Path(a.out).write_text(json.dumps(rows, indent=1, default=str), encoding="utf-8")
        print("details -> %s" % a.out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.strip().split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--source", required=True)
    p.add_argument("--db", required=True)
    for name in ("estimate", "run", "report"):
        p = sub.add_parser(name)
        p.add_argument("--db", required=True)
        p.add_argument("--pilot", required=True)
        p.add_argument("--engines", nargs="*")
        p.add_argument("--model", default=DEFAULT_MODEL)
        if name == "run":
            p.add_argument("--media-root", required=True)
            p.add_argument("--confirm", action="store_true")
        if name == "report":
            p.add_argument("--gold", required=True)
            p.add_argument("--focus")
            p.add_argument("--out")
    a = ap.parse_args(argv)
    {"prepare": cmd_prepare, "estimate": cmd_estimate, "run": cmd_run, "report": cmd_report}[a.cmd](a)


if __name__ == "__main__":
    main()
