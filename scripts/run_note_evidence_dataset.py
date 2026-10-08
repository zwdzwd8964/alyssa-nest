"""G18 §3.11 (S8b) — the archive run: read the descriptions of ONE inactive dataset with the LLM.

USAGE
-----
    python scripts/run_note_evidence_dataset.py <dataset id>                       # count + estimate only
    python scripts/run_note_evidence_dataset.py <dataset id> --confirm             # spend: run the reading
    python scripts/run_note_evidence_dataset.py --db path/to/copy.db [--prepare] [--confirm] [--limit N]

A one-off development step, not an in-app feature. It takes an EXPLICIT registered dataset id
(``databases.json``) — or, for a rehearsal on a scratch copy, an explicit ``--db`` path — and
REFUSES the active dataset (the app's background job and the maker's button read that one), so
the active dataset never changes and Alyssa's captures are unaffected.

For a registered id it first runs ``databases.prepare(path)``: a verified safety backup plus the
one-time passes (G15.3, G16, G18 rules + map estimate, $0, never an LLM call). ``--prepare`` does
the same for a ``--db`` copy. It then prints how many descriptions have no current AI reading and
the ESTIMATED cost (usage x the price table, never the bill) and stops, unless ``--confirm`` is
given: then it calls the note job's own run function (``note_jobs.run('maker')``) synchronously
under ``db.pinned(path)``. Every call is logged (decision_log ``outbound_llm``) and ledgered
(api_usage, step ``note-evidence``) INSIDE that dataset; the spend is printed at the end.
A cached reading (same text, prompt version and model) is never paid for twice.
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def resolve(dataset_id, db_path):
    """(path, registered) for an explicit dataset id or ``--db`` path; refuses the active one."""
    from nest import databases

    active = Path(databases.active_path()).resolve()
    if dataset_id and db_path:
        raise SystemExit("give a dataset id OR --db, not both")
    if dataset_id:
        rows = databases.listing()["databases"]
        row = next((r for r in rows if r["id"] == dataset_id), None)
        if row is None:
            raise SystemExit(f"no registered dataset with id {dataset_id!r} "
                             f"(known: {', '.join(r['id'] for r in rows) or 'none'})")
        path, registered = Path(row["path"]), True
        if row.get("active"):
            raise SystemExit(f"'{row['label']}' is the ACTIVE dataset: refused. Use the maker's "
                             "'Read descriptions (LLM)' button on /develop/notes for it.")
    elif db_path:
        path, registered = Path(db_path), False
    else:
        raise SystemExit("name a registered dataset id, or --db path/to/file.db")
    if path.resolve() == active:
        raise SystemExit(f"{path} is the ACTIVE dataset: refused (use the maker's button for it)")
    if not databases.is_nest_database(path):
        raise SystemExit(f"{path} is not a readable Nest database")
    return path, registered


def _spend(path):
    import sqlite3
    conn = sqlite3.connect(path)
    try:
        row = conn.execute("SELECT COUNT(*), COALESCE(SUM(estimated_cost), 0) FROM api_usage "
                           "WHERE step = 'note-evidence'").fetchone()
        return int(row[0]), float(row[1])
    finally:
        conn.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.strip().split("\n")[0])
    ap.add_argument("dataset", nargs="?", help="a registered dataset id (not the active one)")
    ap.add_argument("--db", help="an explicit Nest database file (a rehearsal copy)")
    ap.add_argument("--prepare", action="store_true", help="with --db: run databases.prepare first")
    ap.add_argument("--limit", type=int, default=None, help="read at most N descriptions (the first N by id)")
    ap.add_argument("--confirm", action="store_true", help="ACTUALLY call the LLM (default: count + estimate)")
    args = ap.parse_args(argv)

    from nest import databases, db
    from nest.enrichment import note_jobs, note_llm
    from nest.repository import Repository
    from nest.sources import llm

    path, registered = resolve(args.dataset, args.db)
    print(f"database : {path}{' (registered)' if registered else ' (explicit file)'}")
    if registered or args.prepare:
        prep = databases.prepare(path)
        print(f"prepared : G15.3 {prep.get('g15_3')!r:.80} · G16 {prep.get('g16')!r:.80} · "
              f"G18 {prep.get('g18')!r:.120}")
    with db.pinned(path):
        repo = Repository()
        settings = repo.get_settings()
        provider = llm.get_provider(settings)
        model = note_llm.model_for(provider, settings)
        conn = db.connect(path)
        try:
            cnt = note_jobs.counts(conn, settings)
            cands, _ = note_jobs._candidates(conn, "maker", model, {})
            rows = note_jobs._classify_all(conn, model)
        finally:
            conn.close()
        ids = [lid for lid, _h in cands]
        if args.limit is not None:
            ids = ids[:max(0, args.limit)]
        todo = {lid: rows[lid] for lid in ids if lid in rows}
        est = note_llm.estimate_cost([c["text"] for c in todo.values()], model, settings)
        print(f"model    : {model} · LLM key {'present' if provider.available(settings) else 'MISSING'}"
              f" · dataset LLM switch {'on' if cnt['enabled'] else 'OFF'}")
        print(f"state    : {cnt['with_text']} with a description · {cnt['read']} read · "
              f"{cnt['read_old']} read with an older prompt/model · {cnt['owed']} queued · "
              f"{cnt['not_read']} never read · {cnt['failed']} failed · {cnt['skipped']} skipped")
        print(f"to read  : {len(ids)} description(s) · ESTIMATED ${est['low']:.2f}-${est['high']:.2f}")
        if not args.confirm:
            print("mode     : dry run — nothing was sent (pass --confirm to read them)")
            return 0
        if not ids:
            print("nothing to read")
            return 0
        if not provider.available(settings):
            raise SystemExit("no LLM key (NEST_OPENAI_API_KEY or the dataset's secret setting): nothing sent")
        if not cnt["enabled"]:
            raise SystemExit("the dataset's note_evidence_llm setting is off: nothing sent")
        calls0, cost0 = _spend(path)
        done = {"n": 0}

        def progress(n=1):
            done["n"] += n
            if done["n"] % 10 == 0:
                print(f"  ... {done['n']} / {len(ids)}")
        tally = note_jobs.run("maker", progress=progress, provider=provider, settings=settings,
                              require_active=False, db_path=path, ids=set(ids))
    calls1, cost1 = _spend(path)
    print(f"result   : {tally['read']} read · {tally['failed']} failed attempt(s) · {tally['calls']} call(s)"
          f" · {tally['cached']} cached · {tally['skipped']} skipped"
          + (f" · stopped: {tally['stopped']}" if tally.get("stopped") else ""))
    print(f"spend    : {calls1 - calls0} ledger row(s), ESTIMATED ${cost1 - cost0:.4f} "
          f"(logged in this dataset: decision_log outbound_llm + api_usage step 'note-evidence')")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
