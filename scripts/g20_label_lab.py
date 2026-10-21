"""G20 — build and feed the photo labeling lab (nest/vision/label_lab.py) from SCRATCH database copies.

USAGE
-----
    # batch "pilot": the 20 pilot listings already read by the survivor ($0)
    python -I scripts/g20_label_lab.py build-pilot --db data_test/g20/pilot_v2.db \\
        --pilot data_test/g20/pilot_listings.json --images data_test/g20/pilot_images \\
        --gold data_test/g20/gold_labels.jsonl --out data_test/g20/lab

    # batch "active": a sample of the active dataset (a scratch copy; the source is opened read-only)
    python -I scripts/g20_label_lab.py prepare-sample --source <active dataset .db> \\
        --db data_test/g20/lab_active.db --sample data_test/g20/lab/sample_active.json --n 100
    python    scripts/g20_label_lab.py read-sample --db data_test/g20/lab_active.db \\
        --sample data_test/g20/lab/sample_active.json [--confirm]   # SPENDS only with --confirm
    python -I scripts/g20_label_lab.py build-sample --db data_test/g20/lab_active.db \\
        --sample data_test/g20/lab/sample_active.json --out data_test/g20/lab

Every command refuses a database or an output inside a ``data/`` directory. ``read-sample`` without
``--confirm`` only prints the estimate; with it, it reads exactly the sampled photos (a media allowlist)
with the survivor, through the logged provider, into the scratch copy (run without ``-I``: it would hide
a user-site ``openai`` package). Ctrl+C stops after the photo in flight.
"""
import argparse
import json
import random
import sqlite3
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

SURVIVOR = "vision_qa_refute_v1"
MODEL = "gpt-5-mini"
CALLS_PER_PHOTO = 1.9                     # the survivor proposes, then re-checks (an ESTIMATE)


def _refuse_live(*paths):
    for p in paths:
        if p and "data" in [x.lower() for x in Path(p).resolve().parts[:-1]]:
            raise SystemExit("refusing: %s is inside a data/ directory - use a scratch copy" % p)


def _ro(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise SystemExit("no database at %s" % path)
    con = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def _gold(path):
    out = {}
    if path and Path(path).is_file():
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if line.strip():
                g = json.loads(line)
                out[int(g["media_id"])] = g
    return out


def cmd_build_pilot(a):
    from nest.vision import label_lab as ll

    _refuse_live(a.db, a.out)
    pilot = json.loads(Path(a.pilot).read_text(encoding="utf-8"))
    why = {int(k): v for k, v in (pilot.get("why") or {}).items()}
    con = _ro(a.db)
    try:
        media = []
        for lid in pilot["listings"]:
            for (mid,) in con.execute("SELECT id FROM listing_media WHERE listing_id = ? AND variant = 'gallery' "
                                      "ORDER BY position, id", (int(lid),)):
                media.append((int(lid), int(mid)))
        contexts = {mid: why.get(lid, "") for lid, mid in media}
        items = ll.build_items(con, media, "pilot", SURVIVOR, image_dirs=a.images, gold=_gold(a.gold),
                               contexts=contexts)
    finally:
        con.close()
    path = ll.write_manifest(a.out, "pilot", items)
    read = sum(1 for i in items if i.get("ai"))
    print("pilot: %d photos in %d listings (%d with a survivor reading, %d with an agent gold label) -> %s"
          % (len(items), len({i["listing_id"] for i in items}), read, sum(1 for i in items if i.get("gold")), path))


def cmd_prepare_sample(a):
    from nest.vision import store

    _refuse_live(a.db, a.sample)
    source = Path(a.source).resolve()
    if Path(a.db).exists():
        print("using the existing scratch copy %s" % a.db)
    else:
        Path(a.db).parent.mkdir(parents=True, exist_ok=True)
        src = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
        dst = sqlite3.connect(a.db)
        try:
            src.backup(dst)
            ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            src.close()
            dst.close()
        if ok != "ok":
            Path(a.db).unlink(missing_ok=True)
            raise SystemExit("the copy failed integrity_check (%s) - nothing kept" % ok)
        print("copied %s -> %s (integrity_check: ok)" % (source, a.db))
    con = _ro(a.db)
    try:
        rows = con.execute("SELECT listing_id, id, position FROM listing_media WHERE " + store.readable_gallery()
                           + " ORDER BY listing_id, position, id").fetchall()
    finally:
        con.close()
    by = {}
    for r in rows:
        by.setdefault(int(r["listing_id"]), []).append(int(r["id"]))
    rng = random.Random(a.seed)
    listings = sorted(by)
    rng.shuffle(listings)
    media = []
    for lid in listings:                  # spread across each gallery: first, a third, two thirds, last
        g = by[lid]
        picks = sorted({0, len(g) // 3, (2 * len(g)) // 3, len(g) - 1})[:a.per_listing]
        media += [(lid, g[i]) for i in picks]
        if len(media) >= a.n:
            break
    media = media[:a.n]
    Path(a.sample).parent.mkdir(parents=True, exist_ok=True)
    Path(a.sample).write_text(json.dumps({"seed": a.seed, "media": media}, indent=1), encoding="utf-8")
    print("sampled %d photos from %d listings -> %s" % (len(media), len({m[0] for m in media}), a.sample))


def _sample(path):
    return [(int(l), int(m)) for l, m in json.loads(Path(path).read_text(encoding="utf-8"))["media"]]


def _unread(con, media):
    have = {r[0] for r in con.execute("SELECT DISTINCT media_id FROM media_vision WHERE engine = ? AND "
                                      "parse_status = 'analyzed'", (SURVIVOR,))}
    return [(l, m) for l, m in media if m not in have]


def cmd_read_sample(a):
    _refuse_live(a.db)
    media = _sample(a.sample)
    con = _ro(a.db)
    try:
        todo = _unread(con, media)
        row = con.execute("SELECT SUM(estimated_cost), SUM(images) FROM api_usage WHERE step = 'vision-analyze' "
                          "AND model = ? AND images > 0", (MODEL,)).fetchone()
    finally:
        con.close()
    per_call = (row[0] / row[1]) if row and row[1] else 0.0044
    usd = len(todo) * CALLS_PER_PHOTO * per_call
    print("sample: %d photos, %d not yet read by %s -> ~%d image calls ~ $%.2f (an ESTIMATE; the pilot's real rate "
          "was ~$0.004 per photo)" % (len(media), len(todo), SURVIVOR, round(len(todo) * CALLS_PER_PHOTO), usd))
    if not a.confirm:
        print("nothing sent - add --confirm to spend")
        return
    import importlib.util
    from nest import db
    from nest.repository import Repository
    from nest.vision import analyze_listing
    from nest.vision.provider import available_vision
    if not available_vision({}):
        raise SystemExit("no NEST_OPENAI_API_KEY in the environment - nothing sent")
    if importlib.util.find_spec("openai") is None:
        raise SystemExit("the openai package is not importable here (run without -I?) - nothing sent")
    plan = {}
    for lid, mid in todo:
        plan.setdefault(lid, []).append(mid)
    with db.pinned(Path(a.db).resolve()):
        repo = Repository()
        cancel = threading.Event()
        for i, (lid, mids) in enumerate(plan.items(), 1):
            out = _analyze_with_allowlist(analyze_listing, repo, lid, mids, cancel)
            print("  %2d/%d listing %d | %d photo(s) asked | %d call(s)" % (i, len(plan), lid, len(mids),
                                                                         (out or {}).get("calls_made", 0)))
            if cancel.is_set():
                print("stopped after the photo in flight - every paid reading is stored; a re-run resumes")
                return
    print("done")


def _analyze_with_allowlist(analyze_listing, repo, lid, mids, cancel):
    """The tournament runner's Ctrl+C-safe worker (pinned database), reading ONLY ``mids``."""
    import g20_tournament

    def only(repo_, lid_, engine_name=None, model=None, prefilter_k=None, cancel=None):
        return analyze_listing(repo_, lid_, engine_name=engine_name, model=model, prefilter_k=prefilter_k,
                               cancel=cancel, media_ids=set(mids))
    return g20_tournament._analyze_interruptibly(only, repo, lid, SURVIVOR, MODEL, cancel)


def cmd_build_sample(a):
    from nest.vision import label_lab as ll

    _refuse_live(a.db, a.out)
    media = _sample(a.sample)
    con = _ro(a.db)
    try:
        items = ll.build_items(con, media, "active", SURVIVOR, image_dirs=a.images or [])
    finally:
        con.close()
    path = ll.write_manifest(a.out, "active", items)
    print("active: %d photos (%d with a survivor reading) -> %s" % (len(items), sum(1 for i in items if i.get("ai")),
                                                                     path))


def cmd_import_claude(a):
    """Append Claude's labels (a labeling run's result: [{i, final: {listing_summary, labels}}]) to the lab,
    validated like a form; a label for a photo outside its listing's targets is refused, never guessed."""
    from nest.vision import label_lab as ll

    _refuse_live(a.out)
    groups = json.loads(Path(a.groups).read_text(encoding="utf-8"))
    result = json.loads(Path(a.result).read_text(encoding="utf-8"))
    items = {i["key"]: i for i in ll.load_items(a.out)}
    saved = refused = summaries = 0
    missing = set()
    for r in result:
        g = groups[int(r["i"])]
        targets = {t["key"] for t in g["targets"]}
        final = r.get("final") or {}
        got = set()
        for raw in final.get("labels") or []:
            key = raw.get("key")
            if key not in targets or key not in items:
                refused += 1
                print("refused: %s is not a target of listing %s" % (key, g["listing_id"]))
                continue
            ll.save_claude_label(a.out, items[key], ll.clean_claude_label(items[key], raw), a.model, run=a.run)
            got.add(key)
            saved += 1
        missing |= targets - got
        if final.get("listing_summary"):
            ll.save_claude_listing(a.out, g["batch"], g["listing_id"], final["listing_summary"], a.model, run=a.run)
            summaries += 1
    print("saved %d labels and %d listing summaries; refused %d; targets without a label: %d %s"
          % (saved, summaries, refused, len(missing), sorted(missing)[:10]))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("build-pilot")
    s.add_argument("--db", required=True)
    s.add_argument("--pilot", required=True)
    s.add_argument("--images", required=True, action="append",
                   help="a folder of m<media_id>.webp files; repeat it, the first folder holding a photo wins")
    s.add_argument("--gold")
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_build_pilot)
    s = sub.add_parser("prepare-sample")
    s.add_argument("--source", required=True)
    s.add_argument("--db", required=True)
    s.add_argument("--sample", required=True)
    s.add_argument("--n", type=int, default=100)
    s.add_argument("--per-listing", type=int, default=4)
    s.add_argument("--seed", type=int, default=20261017)
    s.set_defaults(fn=cmd_prepare_sample)
    s = sub.add_parser("read-sample")
    s.add_argument("--db", required=True)
    s.add_argument("--sample", required=True)
    s.add_argument("--confirm", action="store_true")
    s.set_defaults(fn=cmd_read_sample)
    s = sub.add_parser("build-sample")
    s.add_argument("--images", action="append", help="as for build-pilot (e.g. the high-resolution folder first)")
    s.add_argument("--db", required=True)
    s.add_argument("--sample", required=True)
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_build_sample)
    s = sub.add_parser("import-claude")
    s.add_argument("--result", required=True)
    s.add_argument("--groups", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--model", default="claude-opus-5-5")
    s.add_argument("--run", default="")
    s.set_defaults(fn=cmd_import_claude)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
