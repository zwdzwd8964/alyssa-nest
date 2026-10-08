"""G18 §3.10 (D15) — READ-ONLY report: old intake values the listing's own description contradicts.

USAGE
-----
    python scripts/audit_note_evidence.py <dataset id | path/to/file.db>
    python scripts/audit_note_evidence.py <dataset> --kind derived        # another recorded conflict kind

A query over the conflicts the G18 reconciler already RECORDED (``attributes.note_evidence.conflicts``,
kind ``intake_no_provenance`` by default: a value parsed at intake, with no provenance, that the
description contradicts — the old negation-bug candidates). One detector, never a second one. It opens
the database read-only and changes nothing; whether to correct any value is the Human's call.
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
    from nest import data_foundation as df
    from nest import databases
    from nest.enrichment import note_evidence as ne

    ap = argparse.ArgumentParser(description=__doc__.strip().split("\n")[0])
    ap.add_argument("dataset", help="a registered dataset id, or a path to a .db file")
    ap.add_argument("--kind", default="intake_no_provenance", choices=list(ne.CONFLICT_KINDS))
    args = ap.parse_args(argv)

    path = resolve_dataset(args.dataset)
    conn = databases.open_readonly(path)
    try:
        rows = df.audit_note_conflicts(conn, args.kind)
    finally:
        conn.close()
    print(f"database : {path} (read-only)")
    print(f"kind     : {args.kind} · conflicts: {len(rows)}")
    for r in rows:
        print(f"  #{r['listing_id']} {r['target']}: stored {ne.show_value(r['kept'])} · the description "
              f"says {ne.show_value(r['text'])} — \"{(r['quote'] or '')[:100]}\" ({r['address']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
