"""Collapse redundant ``media_vision`` rows to ONE row per (media_id, engine, model).

WHY THESE ROWS EXIST
--------------------
The host-dependent cache key (``store.get_cached`` keyed on ``content_hash``: the local file's
byte-hash where the image archive exists, ``sha256(source_url)`` where it does not) made the hosted
mine MISS the cache and re-analyze photos already analyzed locally. Each re-analysis appended a new
row with a different ``content_hash``. The cache fix removes the CAUSE; this script is only about the
RESIDUE.

    !!  GOVERNANCE — READ BEFORE USING --apply  !!
    This script DELETES rows, and that is a HUMAN decision, not an agent's (I7).
      * NORTH_STAR I6 ("Append-only memory ... no delete path ... violation: trimming/rewriting
        history") names fossils / decision_log / lineage — it does NOT name media_vision.
      * BUT nest/vision/store.py's own docstring binds this table to it:
        "Additive + append-only (I6): a re-analysis mints a new row; nothing is trimmed."
      * AND the duplicates are HARMLESS: every reader already collapses to the newest row
        (present.listing_view keeps latest[media_id]; store.get_cached is ORDER BY id DESC LIMIT 1).
    So the honest default is DO NOTHING. This script therefore REPORTS unless you pass --apply.

USAGE
-----
    python scripts/dedup_media_vision.py --db data/nest.prod-verify.db            # report only
    python scripts/dedup_media_vision.py --db /path/to/nest.db --apply            # actually delete

Idempotent: a second --apply run removes 0 rows. Take a DB backup before --apply.
"""
import argparse
import sqlite3
import sys

# The survivor of each (media_id, engine, model) group: the newest ANALYZED row, else — when the
# group has no analyzed row at all — the newest row, so a group is never emptied.
KEEP_SQL = """
SELECT COALESCE(MAX(CASE WHEN parse_status='analyzed' THEN id END), MAX(id)) AS keep_id
FROM media_vision GROUP BY media_id, engine, model
"""
DELETE_SQL = "DELETE FROM media_vision WHERE id NOT IN (SELECT keep_id FROM ({}))".format(KEEP_SQL)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", required=True, help="path to the SQLite DB")
    ap.add_argument("--apply", action="store_true",
                    help="ACTUALLY DELETE the redundant rows (default: report only)")
    args = ap.parse_args()

    conn = sqlite3.connect(args.db)
    one = lambda sql: conn.execute(sql).fetchone()[0]                       # noqa: E731

    total = one("SELECT COUNT(*) FROM media_vision")
    groups = one("SELECT COUNT(*) FROM (SELECT 1 FROM media_vision GROUP BY media_id, engine, model)")
    redundant = total - groups

    print("db                    : {}".format(args.db))
    print("media_vision rows     : {}".format(total))
    print("distinct (media,eng,mo): {}".format(groups))
    print("redundant rows        : {}".format(redundant))
    # a group whose ONLY rows are non-analyzed keeps its newest row (nothing is ever emptied)
    print("groups with 0 analyzed: {}".format(one(
        "SELECT COUNT(*) FROM (SELECT 1 FROM media_vision GROUP BY media_id, engine, model "
        "HAVING SUM(parse_status='analyzed')=0)")))

    if not redundant:
        print("\nnothing to do — already one row per (media_id, engine, model).")
        return 0

    if not args.apply:
        print("\nREPORT ONLY. Nothing was changed.")
        print("Deleting is a HUMAN call (I7) and sits against store.py's stated append-only (I6)")
        print("invariant; the duplicates are harmless (every reader takes the newest row).")
        print("If the Human decides to proceed: re-run with --apply (after a DB backup).")
        return 0

    conn.execute("BEGIN")
    cur = conn.execute(DELETE_SQL)
    removed = cur.rowcount
    conn.commit()
    after = one("SELECT COUNT(*) FROM media_vision")
    print("\nAPPLIED: removed {} redundant rows ({} -> {}).".format(removed, total, after))
    assert after == groups, "post-condition failed: expected exactly one row per group"
    print("post-condition ok: exactly one row per (media_id, engine, model).")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
