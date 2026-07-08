#!/usr/bin/env python3
"""Coordination-pain scanner (read-only, proposal-only).

Part of the Nest coordination bylaw (.orchestra/). It PROPOSES ledger/rung actions for the Human to
ratify; it NEVER writes any governance or ledger file, and never leaves the machine. Wired as a
project-local SessionStart hook (.claude/settings.json) plus a local weekly schedule (see NEST-BINDING.md).

Design rules:
  * ALWAYS exit 0 — a SessionStart hook must never break or block a session.
  * Do only cheap, bounded checks; print a short English proposal only when a real signal fires.
  * Read-only with respect to governance/ledger files. It may write ONLY its own gitignored cache
    (.scan_cache.json) — that is not a governance file.
  * v1 uses STRUCTURAL signals (ledger staleness, chat-count growth). Phrase-level transcript scanning
    is a deliberate future refinement (kept out to avoid noise and non-English literals here, I8).
"""
import os
import sys
import json
import glob
import subprocess


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    repo = os.path.abspath(os.path.join(here, "..", ".."))
    orch = os.path.join(repo, ".orchestra")
    proposals = []

    # Signal 1 — ledger staleness: git HEAD advanced but events.jsonl has not been updated recently.
    try:
        out = subprocess.run(
            ["git", "-C", repo, "log", "-1", "--format=%ct"],
            capture_output=True, text=True, timeout=8,
        ).stdout.strip()
        events_path = os.path.join(orch, "events.jsonl")
        events_mtime = os.path.getmtime(events_path) if os.path.exists(events_path) else 0.0
        if out and (float(out) - events_mtime) > 3 * 86400:
            proposals.append(
                "git HEAD advanced but events.jsonl looks stale (>3 days) "
                "-- archivist: reconcile the ledger against recent commits."
            )
    except Exception:
        pass

    # Signal 2 — chat-count growth (a fragmentation proxy), compared to a private, gitignored baseline.
    try:
        home = os.path.expanduser("~")
        cand = glob.glob(os.path.join(home, ".claude", "projects", "*alyssa-rent-agent*"))
        count = len(glob.glob(os.path.join(cand[0], "*.jsonl"))) if cand else 0
        cache = os.path.join(here, ".scan_cache.json")
        base = 0
        if os.path.exists(cache):
            try:
                base = int(json.load(open(cache)).get("chat_count", 0))
            except Exception:
                base = 0
        if count and base and (count - base) >= 4:
            proposals.append(
                "active chat count grew {}->{} -- possible fragmentation; "
                "navigator/human: review whether a rung change is warranted.".format(base, count)
            )
        if count:
            try:
                json.dump({"chat_count": count}, open(cache, "w"))
            except Exception:
                pass
    except Exception:
        pass

    if proposals:
        print("[coord-scan] coordination-pain candidates (read-only proposal -- ratify or dismiss):")
        for p in proposals:
            print("  - " + p)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
