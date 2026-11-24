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

    # the deep reader (D30): whole listings, high-resolution photos, a zoom tool, two models, one cap
    python    scripts/g20_label_lab.py read-deep --out data_test/g20/lab --listing pilot:557 \
        --cap 8 [--confirm]                                          # SPENDS only with --confirm

    # the same deep reading through Claude Code subagents (the Claude subscription; no API call from here)
    python scripts/g20_label_lab.py cc-pack --out data_test/g20/lab --work <scratch> --skip pilot:557
    #   -> one subagent per pack (they open the photos, zoom with cc-zoom, write JSON, check with cc-check)
    python scripts/g20_label_lab.py cc-import --out data_test/g20/lab --work <scratch> --run deep-cc-1

    # the hub's lab is the master for labels, votes and reveals (D36): push only this machine's files, pull theirs
    python -I scripts/g20_label_lab.py hub-build --out data_test/g20/lab --to <new empty folder> --check-urls 5 \\
        [--seed]                                                     # --seed: the first upload only
    python -I scripts/g20_label_lab.py hub-pull --out data_test/g20/lab --hub <files downloaded from the hub>

Every command refuses a database or an output inside a ``data/`` directory. ``read-sample`` without
``--confirm`` only prints the estimate; with it, it reads exactly the sampled photos (a media allowlist)
with the survivor, through the logged provider, into the scratch copy (run without ``-I``: it would hide
a user-site ``openai`` package). Ctrl+C stops after the photo in flight.
"""
import argparse
import json
import random
import re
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
    """Refuse any path inside, or naming, a data/ directory (patrol 2026-11-23: ``--out .../data`` itself passed
    when only the parents were checked)."""
    for p in paths:
        if p and "data" in [x.lower() for x in Path(p).resolve().parts]:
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


def cmd_read_deep(a):
    """The deep reader (D30) on whole lab listings: every model reads every listing, listing by listing, under
    one spending cap. Without --confirm it only prints the plan and a rough cost range."""
    from nest.vision import deep_reader as dr
    from nest.vision import label_lab as ll

    _refuse_live(a.out)
    items = ll.load_items(a.out)
    if a.all:
        listings = sorted({(i["batch"], i["listing_id"]) for i in items}, key=lambda x: (x[0], x[1]))
    else:
        listings = []
        for spec in a.listing or []:
            batch, _, lid = spec.partition(":")
            listings.append((batch, int(lid)))
    models = [m.strip() for m in a.models.split(",") if m.strip()]
    for m in models:
        if m not in dr.READERS:
            raise SystemExit("unknown model %s (known: %s)" % (m, ", ".join(dr.READERS)))
    run = a.run or "deep-" + ll.now_iso()[:10]
    # done = a complete reading of the listing by the model in THIS run, on any line (a later run's line does not
    # hide it); a reading kept incomplete is read again (review r2 C15, C16)
    done, partial = set(), set()
    for rec in dr._lines(a.out, dr.LISTINGS_FILE):
        if rec.get("run") == run:
            k = (rec.get("batch"), rec.get("listing_id"), rec.get("reader"))
            (done if dr.complete(rec) else partial).add(k)
    partial -= done
    print(json.dumps(dr.plan(items, listings, models), indent=1))
    print("run %s; already done in this run: %d%s" % (run, len(done), "; kept incomplete, to be read again: %d"
                                                      % len(partial) if partial else ""))
    if not a.confirm:
        print("estimate only; add --confirm to spend (cap $%.2f)" % a.cap)
        return
    budget = dr.Budget(a.cap)
    budget.spent = dr.run_spent(a.out, run)     # a resumed run starts from what it already cost (review C10)
    if budget.spent:
        print("run %s has already cost up to $%.3f (known estimates + worst case of unknown calls)" % (run, budget.spent))
    current = None
    try:
        for b, l in listings:
            for m in models:
                if (b, l, m) in done:
                    continue
                current = "%s:%s %s" % (b, l, m)
                r = dr.read_listing(a.out, items, b, l, m, run=run, budget=budget, zoom_rounds=a.zoom_rounds)
                print("%s -> %s" % (current, json.dumps(r)), flush=True)
    except dr.SpendCapReached as e:
        print("STOPPED before the next call (%s): %s" % (current, e))
        print("  a submission already held for %s, if any, was saved as kept_incomplete; the next session of this "
              "run reads it again" % current)
    s = dr.spend(a.out).get(run, {})
    known = sum(v["known"] for v in s.values())
    unknown = sum(v["unknown_max"] for v in s.values())
    print("run %s (estimate): $%.3f known%s; the cap of $%.2f counts up to $%.3f"
          % (run, known, " + up to $%.3f of calls whose cost is unknown" % unknown if unknown else "", a.cap,
             budget.spent))


# --- the deep reading through Claude Code (the Human, 2026-10-21: the Claude subscription, GPT as backup) -------
# A Claude Code subagent reads one listing from a "pack": the same instructions, handbook, contract, examples and
# submit_reading schema as the API reader, the photos as image files it opens, a zoom command that crops with the
# API reader's own crop function, and a check command that finds what a strict schema would have refused.
CC_TOOLS = """\
YOUR TOOLS IN THIS SESSION (they replace the API tools named above):
- To look at an image, open its path with the Read tool. Open every example and every PHOTO below.
- zoom: run
    python "{script}" cc-zoom --out "{lab}" --key {key} --zooms "{zooms}" --photo <n> --box <left> <top> <right> <bottom> --why "<what you check>"
  (thousandths of the photo's width and height). It prints the path of the crop at full resolution: open it
  with Read. Up to {crops} crops for this listing.
- submit_reading: write ONE JSON object that follows the submit_reading schema at the end exactly, with the Write
  tool, to {outfile} . Then run
    python "{script}" cc-check --out "{lab}" --key {key} --file "{outfile}"
  It prints OK, or what is missing or invalid: fix the file and check again until it prints OK.
- Open nothing else: no other file of the lab (never the Human's labels or earlier readings), no other path.
  Write nothing else. Never call any web API.
"""


def _cc_key(a):
    batch, _, lid = a.key.partition(":")
    return batch, int(lid)


def _cc_photo(lab, media_id, local, photos_dir):
    """A full-resolution JPEG of a lab photo for a subagent to open (made once from the high-resolution file)."""
    out = Path(photos_dir) / ("m%s.jpg" % media_id)
    if not out.is_file():
        from PIL import Image

        out.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(local) as img:
            img.convert("RGB").save(out, "JPEG", quality=92)
    return str(out.resolve())


_PACK_PHOTO = re.compile(r"^PHOTO (\d+): open .*?m(\d+)\.jpg\s*$", re.M)


def _cc_order(work, key):
    """The media ids of a listing's PHOTO 1..n exactly as its pack showed them: from the work manifest, or (an
    older manifest) from the pack's own PHOTO lines. None when neither is there (review r2 C1)."""
    work = Path(work)
    try:
        manifest = json.loads((work / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    m = next((x for x in manifest if x.get("key") == key), None)
    if m is None:
        return None
    if m.get("media_ids"):
        return [int(x) for x in m["media_ids"]]
    try:
        text = Path(m["pack"]).read_text(encoding="utf-8")
    except (OSError, KeyError):
        return None
    found = sorted((int(n), int(mid)) for n, mid in _PACK_PHOTO.findall(text))
    return [mid for _n, mid in found] if [n for n, _m in found] == list(range(1, len(found) + 1)) else None


def _cc_items(lab, work, key):
    """The lab items of a listing in the pack's PHOTO order. Raises SystemExit when the pack's order is unknown or
    a photo it showed is no longer in the lab with a local file: never a reading under the wrong photo."""
    from nest.vision import deep_reader as dr
    from nest.vision import label_lab as ll

    batch, _, lid = key.partition(":")
    lid = int(lid)
    current = [i for i in dr.listing_items(ll.load_items(lab), batch, lid) if (i.get("image") or {}).get("local")]
    order = _cc_order(work, key) if work else None
    if order is None:
        if work:
            raise SystemExit("the pack's photo order for %s is unknown (no manifest entry): make the pack again" % key)
        return current
    by_mid = {i["media_id"]: i for i in current}
    missing = [m for m in order if m not in by_mid]
    if missing:
        raise SystemExit("the lab changed since the pack for %s was made: photo(s) %s are gone or have no local "
                         "file; make the pack again" % (key, ", ".join("m%s" % m for m in missing)))
    return [by_mid[m] for m in order]


def _cc_stale(work, key, path):
    """Why a reading file cannot belong to its pack (it is older than the pack), or ''."""
    try:
        manifest = json.loads((Path(work) / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    m = next((x for x in manifest if x.get("key") == key), None)
    if m and m.get("packed_at") and Path(path).stat().st_mtime < float(m["packed_at"]) - 1:
        return "the reading for %s is older than its pack: it belongs to an earlier pack" % key
    return ""


def cmd_cc_pack(a):
    """Write one reading pack per listing (and a manifest the workflow takes as its args), recording each listing's
    PHOTO order by media id so every later step uses that order."""
    from nest.vision import deep_reader as dr
    from nest.vision import label_lab as ll

    _refuse_live(a.out, a.work)
    items = ll.load_items(a.out)
    listings = sorted({(i["batch"], i["listing_id"]) for i in items})
    skip = {tuple(s.split(":")) for s in (a.skip or [])}
    only = {tuple(s.split(":")) for s in (a.only or [])}
    work = Path(a.work)
    for d in ("packs", "photos", "out", "zooms"):
        (work / d).mkdir(parents=True, exist_ok=True)
    script = str(Path(__file__).resolve())
    try:
        earlier = json.loads((work / "manifest.json").read_text(encoding="utf-8")) if only else []
    except (OSError, ValueError):
        earlier = []
    import time as _time

    packed_at = _time.time()
    old = work / "old" / ("%d" % packed_at)
    manifest = []
    for batch, lid in listings:
        if (batch, str(lid)) in skip or (only and (batch, str(lid)) not in only):
            continue
        litems = [i for i in dr.listing_items(items, batch, lid) if (i.get("image") or {}).get("local")]
        if not litems:
            continue
        key = "%s:%s" % (batch, lid)
        stem = "%s_%s" % (batch, lid)
        outfile = str((work / "out" / (stem + ".json")).resolve())
        for leftover in (work / "out" / (stem + ".json"), work / "out" / (stem + ".json.reader.json"),
                         work / "zooms" / (stem + ".jsonl"), work / "zooms" / stem):
            if leftover.exists():                   # an earlier pack's reading, its reader's original (D35) or
                # crops: moved aside, never reused (patrol 2026-11-23: a left-over original named a verifier
                # that never read the new pack)
                old.mkdir(parents=True, exist_ok=True)
                leftover.rename(old / leftover.name)
        worked = not dr.human_labeled(a.out, items, batch, lid)
        examples = dr.human_examples(a.out, items, (batch, lid))
        lines = ["# Deep reading of lab listing %s" % key, "", dr.system_text(worked=worked),
                 CC_TOOLS.format(script=script, lab=str(Path(a.out).resolve()), key=key,
                                 zooms=str((work / "zooms").resolve()), outfile=outfile,
                                 crops=dr.CROPS_PER_ROUND * dr.ZOOM_ROUNDS), "", dr.EXAMPLES_INTRO, ""]
        for n, (item, human) in enumerate(examples, 1):
            path = Path(a.out) / "view_hd" / ("m%s.jpg" % item["media_id"])
            path = str(path.resolve()) if path.is_file() else _cc_photo(a.out, item["media_id"],
                                                                        item["image"]["local"], work / "photos")
            lines += ["EXAMPLE %d: open %s" % (n, path), json.dumps(dr.example_shown(human), ensure_ascii=False), ""]
        facts = dr.listing_parts(litems)[0][1]
        lines += [facts, ""]
        for n, item in enumerate(litems, 1):
            lines.append("PHOTO %d: open %s" % (n, _cc_photo(a.out, item["media_id"], item["image"]["local"],
                                                             work / "photos")))
        lines += ["", "THE submit_reading SCHEMA (JSON Schema; every listed property is required):", "```json",
                  json.dumps(dr.submit_schema(), indent=1), "```", ""]
        pack = work / "packs" / (stem + ".md")
        pack.write_text("\n".join(lines), encoding="utf-8")
        manifest.append({"key": key, "pack": str(pack.resolve()), "out": outfile, "photos": len(litems),
                         "media_ids": [i["media_id"] for i in litems], "examples": len(examples),
                         "example_keys": [i["key"] for i, _h in examples], "worked_readings": worked,
                         "packed_at": packed_at})
    packed = {m["key"] for m in manifest}
    manifest = [m for m in earlier if m.get("key") not in packed] + manifest
    (work / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print("%d packs, %d photos -> %s" % (len(manifest), sum(m["photos"] for m in manifest), work / "manifest.json"))


def cmd_cc_zoom(a):
    """Crop one region of one PHOTO of a listing (the API reader's crop) and print the crop's path. The PHOTO
    numbers are the pack's (its work directory holds the zooms)."""
    from nest.vision import deep_reader as dr
    from nest.vision import label_lab as ll

    _refuse_live(a.out, a.zooms)
    batch, lid = _cc_key(a)
    litems = _cc_items(a.out, Path(a.zooms).parent, a.key)
    if not 1 <= a.photo <= len(litems):
        raise SystemExit("there is no PHOTO %s (this listing has %d)" % (a.photo, len(litems)))
    item = litems[a.photo - 1]
    log = Path(a.zooms) / ("%s_%s.jsonl" % (batch, lid))
    done = len(log.read_text(encoding="utf-8").splitlines()) if log.is_file() else 0
    if done >= dr.CROPS_PER_ROUND * dr.ZOOM_ROUNDS:
        raise SystemExit("no more zooming for this listing: submit the reading")
    try:
        data, used = dr.crop(item["image"]["local"], a.box)
    except ValueError as e:
        raise SystemExit(str(e))
    out = Path(a.zooms) / ("%s_%s" % (batch, lid)) / ("z%02d_photo%d.jpg" % (done + 1, a.photo))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"photo": a.photo, "media_id": item["media_id"], "box": used,
                             "why": ll._clean(a.why, 300)}) + "\n")
    print(str(out.resolve()))


def cmd_cc_check(a):
    """Print OK, or every problem of a written reading (check_submission against the pack's photos)."""
    from nest.vision import deep_reader as dr

    litems = _cc_items(a.out, Path(a.file).resolve().parent.parent, a.key)
    stale = _cc_stale(Path(a.file).resolve().parent.parent, a.key, a.file)
    if stale:
        print(stale)
        raise SystemExit(1)
    try:
        sub = json.loads(Path(a.file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print("not readable as JSON: %s" % e)
        raise SystemExit(1)
    problems = dr.check_submission(sub, len(litems))
    if problems:
        print("\n".join(problems))
        raise SystemExit(1)
    print("OK")


def _cc_record(a, key, sub, problems, litems, zooms, imported, out_path=None, work=None):
    """The raw submission and what became of it (how many photos were imported), one line per import. When a
    verifier corrected the reading (D35), the reader's original (``<out>.reader.json``) is kept beside it; an
    original older than the listing's pack belongs to an earlier reading and is never attached (patrol
    2026-11-23)."""
    from nest.vision import label_lab as ll

    rec = {"key": key, "at": ll.now_iso(), "model": a.model, "run": a.run, "via": "claude-code",
           "imported": bool(imported), "photos_imported": imported, "problems": problems,
           "media_ids": [i["media_id"] for i in litems], "zooms": zooms, "submission": sub}
    original = Path(str(out_path) + ".reader.json") if out_path else None
    if original is not None and original.is_file() and work is not None and _cc_stale(work, key, original):
        rec["reader_submission_ignored"] = "older than the pack: an earlier reading's original"
    elif original is not None and original.is_file():
        try:
            rec["reader_submission"] = json.loads(original.read_text(encoding="utf-8"))
            rec["via"] = "claude-code reader + verifier"
        except ValueError:
            rec["reader_submission_unreadable"] = True
    with open(Path(a.out) / "claude_submissions.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")


def cmd_cc_import(a):
    """Bring the subagents' readings into the lab as Claude's labels (the page's pre-fill). Only a reading that
    passes check_submission is imported (unless --accept-incomplete: then only its finished photos, each line
    marked); photos are matched by the pack's own order; each listing is imported on its own, so one bad reading
    stops nothing else; the raw submission is written first (claude_submissions.jsonl). Re-running appends the
    same labels again (the newest line wins), so it is safe (review r2 C1, C2, C5)."""
    from nest.vision import deep_reader as dr
    from nest.vision import label_lab as ll

    _refuse_live(a.out, a.work)
    work = Path(a.work)
    manifest = json.loads((work / "manifest.json").read_text(encoding="utf-8"))
    saved = listings = 0
    bad = []
    for m in manifest:
        key = m["key"]
        if key in (a.skip or []):
            continue
        batch, _, lid = key.partition(":")
        lid = int(lid)
        if not Path(m["out"]).is_file():
            bad.append((key, "no reading (the subagent wrote none)"))
            continue
        try:
            litems = _cc_items(a.out, work, key)
            stale = _cc_stale(work, key, m["out"])
            if stale:
                bad.append((key, stale))
                continue
            sub = json.loads(Path(m["out"]).read_text(encoding="utf-8"))
            problems = dr.check_submission(sub, len(litems))
            accept = not problems or a.accept_incomplete
            zlog = work / "zooms" / ("%s_%s.jsonl" % (batch, lid))
            zooms = [json.loads(x) for x in zlog.read_text(encoding="utf-8").splitlines() if x.strip()] \
                if zlog.is_file() else []
            if not accept:
                _cc_record(a, key, sub, problems, litems, zooms, imported=0, out_path=m["out"], work=work)
                bad.append((key, "not imported: " + "; ".join(problems[:5])))
                continue
            by_n, _dupes, _bad = dr._photo_map(sub, len(litems))   # the first copy, as the check reads it
            labels = []
            for n, item in enumerate(litems, 1):
                if n not in by_n or dr.photo_check(by_n[n], n):
                    continue                    # a photo with any problem of its own keeps its earlier pre-fill
                label = dr.to_label(item, by_n[n])
                label["zooms"] = [z for z in zooms if z.get("media_id") == item["media_id"]]
                if problems:
                    label["status"], label["problems"] = "kept_incomplete", problems
                labels.append((item, label))
            lst = sub.get("listing")
            summary = dr.to_summary(lst) if isinstance(lst, dict) and not any(
                pr.startswith("listing") or pr.startswith("the listing") for pr in problems) else None
            for item, label in labels:
                ll.save_claude_label(a.out, item, label, a.model, run=a.run)
                saved += 1
            if summary is not None:
                ll.save_claude_listing(a.out, batch, lid, summary, a.model, run=a.run,
                                       status="kept_incomplete" if problems else None, problems=problems)
                listings += 1
            _cc_record(a, key, sub, problems, litems, zooms, imported=len(labels), out_path=m["out"], work=work)
            if problems:
                bad.append((key, "imported incomplete (finished photos only): " + "; ".join(problems[:5])))
        except SystemExit as e:
            bad.append((key, str(e)))
        except Exception as e:                                     # one listing never stops the others
            bad.append((key, "import failed: %s: %s" % (type(e).__name__, e)))
    print("saved %d photo labels and %d listing readings; listings not (fully) imported: %d"
          % (saved, listings, len(bad)))
    for k, why in bad:
        print("  %s: %s" % (k, why))


# The hub's photo lab is the master for what people write on it (D36, 2026-11-23): the Human's labels, the
# votes and reveals, and the blind salt (written once). This machine owns what is read here: the manifests,
# Claude's and the API readers' files, the local Chinese pack. hub-build writes the copy to upload (the hub's
# own files only with --seed, at the first upload); hub-pull brings the hub's files back after checking that
# each local file is a prefix of the hub's, so nothing either side wrote is ever lost (I6).
HUB_OWNED = ("labels.jsonl", "blind_votes.jsonl", "blind.json")
HD_SUFFIX = "uncropped_scaled_within_1536_1152.webp"
_CDN = re.compile(r"^(https://photos\.zillowstatic\.com/fp/[0-9a-f]+)-[A-Za-z0-9_]+\.(?:webp|jpg|jpeg|png)$")


def _hub_photo(photo):
    """A manifest photo for the hub: no local path (meaningless there), the CDN url at high resolution."""
    if not isinstance(photo, dict):
        return photo
    photo = {k: v for k, v in photo.items() if k != "local"}
    m = _CDN.match(photo.get("url") or "")
    if m:
        photo["url"] = "%s-%s" % (m.group(1), HD_SUFFIX)
    return photo


def cmd_hub_build(a):
    """Write the hub's copy of the lab (top-level .json / .jsonl files only; never the images, the scratch
    database or the backups) into --to, and print each file's size, lines and sha256 to check the upload by."""
    import hashlib

    _refuse_live(a.out, a.to)
    src, out = Path(a.out), Path(a.to)
    if out.resolve() == src.resolve():
        raise SystemExit("--to must be a separate folder, never the lab itself")
    if out.exists() and any(out.iterdir()):
        # an earlier build's files would ride along (a --seed run's labels uploaded over the hub's: I6)
        raise SystemExit("refusing: %s is not empty; build into a new, empty folder" % out)
    out.mkdir(parents=True, exist_ok=True)
    urls = []
    for f in sorted(src.iterdir()):
        if not f.is_file() or f.suffix not in (".json", ".jsonl"):
            continue
        if f.name in HUB_OWNED and not a.seed:
            continue                              # the hub's own: written there, never overwritten from here
        raw = f.read_bytes()
        if f.suffix == ".jsonl":
            raw = raw[: raw.rfind(b"\n") + 1]     # complete lines only (a running import may be appending)
        if f.name.startswith("items_") and f.suffix == ".jsonl":
            lines = []
            for line in raw.decode("utf-8").split("\n"):
                if line.strip():
                    item = json.loads(line)
                    item["image"] = _hub_photo(item.get("image"))
                    if isinstance(item.get("listing"), dict):
                        item["listing"]["photos"] = [_hub_photo(p) for p in item["listing"].get("photos") or []]
                    lines.append(json.dumps(item, ensure_ascii=False))
                    urls.append((item.get("image") or {}).get("url") or "")
            raw = ("\n".join(lines) + "\n").encode("utf-8") if lines else b""
        (out / f.name).write_bytes(raw)
        print("%-34s %9d bytes %5d lines  sha256 %s" % (f.name, len(raw), raw.count(b"\n"),
                                                       hashlib.sha256(raw).hexdigest()))
    if a.seed:
        print("SEED: this copy carries this machine's %s. Upload it only while the hub has no labels or votes "
              "(the first upload); later, build without --seed and hub-pull first." % ", ".join(HUB_OWNED))
    else:
        print("the hub's own files (%s) are left out: they are the master there; pull them with hub-pull"
              % ", ".join(HUB_OWNED))
    # the hub shows each photo from its CDN url (no local file there): open a few of the rewritten urls first
    distinct = sorted({u for u in urls if u})
    sample = random.Random(7).sample(distinct, min(max(a.check_urls, 0), len(distinct)))
    import urllib.request

    for u in sample:
        try:
            req = urllib.request.Request(u, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                print("  url check %s %s %s" % (r.status, r.headers.get("Content-Type"), u[-64:]))
        except Exception as e:                                       # reported, never silently passed
            raise SystemExit("an image url does not open (%s): %s; do not upload this copy" % (e, u))


def cmd_hub_pull(a):
    """Bring the hub's own files (downloaded into --hub) into the local lab: each local file must be a prefix of
    the hub's (the blind salt identical), else nothing is written and the difference is named; then only the
    hub's new lines are appended."""
    _refuse_live(a.out, a.hub)
    hub, lab = Path(a.hub), Path(a.out)
    plan = []
    for name in HUB_OWNED:
        theirs = hub / name
        if not theirs.is_file():
            continue
        h = theirs.read_bytes()
        mine = (lab / name).read_bytes() if (lab / name).is_file() else b""
        if name.endswith(".jsonl"):
            h = h[: h.rfind(b"\n") + 1]
            if not h.startswith(mine):
                raise SystemExit("refusing: the local %s is not a prefix of the hub's (both sides wrote it); "
                                 "nothing was written" % name)
            plan.append((name, h[len(mine):]))
        elif mine and mine != h:
            raise SystemExit("refusing: the local %s differs from the hub's; nothing was written" % name)
        elif not mine:
            plan.append((name, h))
    for name, tail in plan:
        if tail:
            with open(lab / name, "ab") as fh:
                fh.write(tail)
        print("%-20s +%d line(s)" % (name, tail.count(b"\n")))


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

    s = sub.add_parser("read-deep")
    s.add_argument("--out", required=True, help="the lab directory")
    s.add_argument("--listing", action="append", help="batch:listing_id (repeatable)")
    s.add_argument("--all", action="store_true", help="every listing in the lab")
    s.add_argument("--models", default="claude-opus-5-5,gpt-6-astra")
    s.add_argument("--cap", type=float, required=True, help="the spending cap in USD for this session")
    s.add_argument("--run", default="", help="a run name; listings already read in this run are skipped")
    s.add_argument("--zoom-rounds", type=int, default=3, help="rounds in which a model may ask for crops")
    s.add_argument("--confirm", action="store_true")
    s.set_defaults(fn=cmd_read_deep)

    s = sub.add_parser("cc-pack")
    s.add_argument("--out", required=True, help="the lab directory")
    s.add_argument("--work", required=True, help="a scratch directory for the packs, photos, readings and crops")
    s.add_argument("--skip", action="append", help="batch:listing_id to leave out (repeatable)")
    s.add_argument("--only", action="append", help="batch:listing_id to pack, leaving out the rest (repeatable)")
    s.set_defaults(fn=cmd_cc_pack)

    s = sub.add_parser("cc-zoom")
    s.add_argument("--out", required=True)
    s.add_argument("--key", required=True)
    s.add_argument("--zooms", required=True)
    s.add_argument("--photo", type=int, required=True)
    s.add_argument("--box", type=float, nargs=4, required=True)
    s.add_argument("--why", default="")
    s.set_defaults(fn=cmd_cc_zoom)

    s = sub.add_parser("cc-check")
    s.add_argument("--out", required=True)
    s.add_argument("--key", required=True)
    s.add_argument("--file", required=True)
    s.set_defaults(fn=cmd_cc_check)

    s = sub.add_parser("cc-import")
    s.add_argument("--out", required=True)
    s.add_argument("--work", required=True)
    s.add_argument("--model", default="claude-opus-5-5")
    s.add_argument("--run", required=True)
    s.add_argument("--skip", action="append", help="batch:listing_id to leave out (repeatable)")
    s.add_argument("--accept-incomplete", action="store_true",
                   help="also import a reading that fails cc-check (its finished photos only, each line marked)")
    s.set_defaults(fn=cmd_cc_import)

    s = sub.add_parser("hub-build", help="write the hub's copy of the lab (D36)")
    s.add_argument("--out", required=True, help="the local lab")
    s.add_argument("--to", required=True, help="a separate scratch folder to write the copy into")
    s.add_argument("--seed", action="store_true", help="the first upload only: include the hub's own files")
    s.add_argument("--check-urls", type=int, default=0,
                   help="open this many of the rewritten image urls (HEAD) and stop if one fails; use 5 before an upload")
    s.set_defaults(fn=cmd_hub_build)
    s = sub.add_parser("hub-pull", help="append the hub's new labels / votes to the local lab (D36)")
    s.add_argument("--out", required=True, help="the local lab")
    s.add_argument("--hub", required=True, help="a folder holding the files downloaded from the hub")
    s.set_defaults(fn=cmd_hub_pull)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
