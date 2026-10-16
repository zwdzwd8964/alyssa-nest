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
engine with the same model is free) and resumable; Ctrl+C stops between listings. Images are read from
the local archive under ``--media-root`` (the folder the stored ``data/media/...`` paths are relative to),
else from the CDN url.
"""
import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEFAULT_MODEL = "gpt-5-mini"
FALLBACK_USD_PER_IMAGE_CALL = 0.0044            # the local ledger's average, 2026-10-16 (an estimate)
# Image calls per photo, by design (§3.11). Estimates: the real bill is read back from api_usage.
CALLS_PER_PHOTO = {"vision_qa_single_v1": 1.0, "vision_qa_triage_v1": 2.0, "vision_qa_listing_v1": 1.4,
                   "vision_qa_refute_v1": 1.8, "vision_qa_ledger_v1": 0.8}


def _pilot(path):
    return [int(x) for x in json.loads(Path(path).read_text(encoding="utf-8"))["listings"]]


def _refuse_live(db_path):
    parts = [p.lower() for p in Path(db_path).resolve().parts]
    if "data" in parts[:-1]:
        raise SystemExit("refusing: %s is inside a data/ directory — use a scratch copy (prepare)" % db_path)


def cmd_prepare(a):
    _refuse_live(a.db)
    if Path(a.db).exists():
        raise SystemExit("refusing to overwrite %s — delete it yourself if you mean to start over" % a.db)
    Path(a.db).parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect("file:%s?mode=ro" % Path(a.source).resolve().as_posix(), uri=True)
    dst = sqlite3.connect(a.db)
    src.backup(dst)
    ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
    print("copied %s -> %s (integrity_check: %s)" % (a.source, a.db, ok))
    src.close()
    dst.close()


def _usd_per_image_call(conn, model):
    row = conn.execute("SELECT SUM(estimated_cost), SUM(images) FROM api_usage WHERE step='vision-analyze' "
                       "AND model=? AND images>0", (model,)).fetchone()
    return (row[0] / row[1]) if row and row[1] else FALLBACK_USD_PER_IMAGE_CALL


def _plan(engines, listings, model):
    from nest import db
    from nest.vision import store
    from nest.vision.engines import _gallery_media, _image_hash

    conn = db.connect()
    try:
        per_call = _usd_per_image_call(conn, model)
        rows, total = [], 0.0
        for e in engines:
            photos = todo = 0
            for lid in listings:
                for m in _gallery_media(conn, lid):
                    photos += 1
                    c = store.get_cached(conn, m["id"], e, model, _image_hash(m))
                    todo += not (c and c.get("parse_status") == "analyzed")
            usd = todo * CALLS_PER_PHOTO.get(e, 1.0) * per_call
            total += usd
            rows.append((e, photos, todo, usd))
    finally:
        conn.close()
    return rows, total, per_call


def cmd_estimate(a):
    from nest import db
    engines = a.engines or _default_engines()
    with db.pinned(a.db):
        rows, total, per_call = _plan(engines, _pilot(a.pilot), a.model)
    print("model %s | %.4f USD per image call (estimate)" % (a.model, per_call))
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
        try:
            for e in engines:
                calls = 0
                for i, lid in enumerate(listings, 1):
                    out = analyze_listing(repo, lid, engine_name=e, model=a.model, prefilter_k=None)
                    calls += (out or {}).get("calls_made", 0)
                    print("  %-24s %2d/%d listing %d | %d read | %d cached" % (
                        e, i, len(listings), lid, len((out or {}).get("per_image") or []), (out or {}).get("cached", 0)))
                print("%s done (%d top-level calls)" % (e, calls))
        except KeyboardInterrupt:
            print("stopped — a re-run resumes from the cache")


def cmd_report(a):
    from nest import db
    from nest.vision import qa_eval

    gold = qa_eval.load_gold(a.gold)
    focus = set()
    if a.focus:
        focus = {int(r["media_id"]) for r in qa_eval.load_jsonl(a.focus) if r.get("bucket") == "laundry_disagreement"}
    engines = a.engines or _default_engines()
    with db.pinned(a.db):
        conn = db.connect()
        try:
            rows = qa_eval.tournament_table(conn, engines, gold, _pilot(a.pilot), focus=focus)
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
