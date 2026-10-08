"""G18 §3.16 — retract the values read from listing descriptions (and the map estimates).

USAGE
-----
    python scripts/retract_note_evidence.py <dataset id | path/to/file.db>              # dry run (default)
    python scripts/retract_note_evidence.py <dataset> --method llm                      # only values the LLM took part in
    python scripts/retract_note_evidence.py <dataset> --apply                           # actually retract

For every field whose CURRENT provenance is ``listing_text`` (or, without ``--method``, also
``mta_stations``) — never a hand-set value, never a value someone changed since — the value it
replaced is restored (the flat ``supersedes`` entry), else the field goes back to unknown. Each
changed listing gets one decision_log entry and is rescored. Nothing is deleted (I6): every value
stays in decision_log.

A retraction holds while the listing is not read again: its next capture, a search-card merge or a
rules bump re-reads its description. For a full rollback also switch the dataset's
``note_evidence_llm`` setting off and/or check out ``feat/g17-multi-database`` (the design doc §11).
Take a copy of the database first (the G17 runbook).
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def resolve_dataset(ref) -> Path:
    """A registered dataset id (``databases.json``) or a path to a Nest database file."""
    from nest import databases

    p = Path(ref)
    if p.suffix == ".db" and p.is_file():
        return p
    for row in databases.listing()["databases"]:
        if row["id"] == ref:
            return Path(row["path"])
    raise SystemExit(f"no dataset id or database file named {ref!r}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.strip().split("\n")[0])
    ap.add_argument("dataset", help="a registered dataset id, or a path to a .db file")
    ap.add_argument("--method", choices=["llm"], default=None,
                    help="retract only values the LLM took part in (default: every text and map value)")
    ap.add_argument("--apply", action="store_true", help="ACTUALLY retract (default: report only)")
    args = ap.parse_args(argv)

    from nest import data_foundation as df
    from nest import databases, db, services
    from nest.repository import Repository

    path = resolve_dataset(args.dataset)
    if not databases.is_nest_database(path):
        raise SystemExit(f"{path} is not a readable Nest database")
    conn = db.connect(path)
    try:
        rep = df.retract_note_evidence(conn, method=args.method, dry_run=not args.apply)
    finally:
        conn.close()
    print(f"database : {path}")
    print(f"mode     : {'APPLIED' if args.apply else 'dry run (nothing changed; pass --apply)'}"
          f" · method {rep['method']}")
    print(f"listings : {len(rep['listings'])} · fields: {rep['fields']}")
    for lid, changes in sorted(rep["listings"].items()):
        for field, (prior, restored) in sorted(changes.items()):
            print(f"  #{lid} {field}: {prior!r} -> {restored!r}")
    if args.apply and rep["listings"]:
        with db.pinned(path):
            repo = Repository()
            config = services.get_config(repo)
            for lid in sorted(rep["listings"]):
                listing = repo.get_listing(lid)
                if listing is not None:
                    services.score_and_store(repo, listing, config=config, log=False)
        print(f"rescored : {len(rep['listings'])} listing(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
