"""G18 §3.13 — record the LLM's raw readings of the gold-set texts, for the offline evaluation.

USAGE
-----
    python scripts/eval_note_evidence.py --texts data_test/g18/texts_dev.jsonl \\
        --out data_test/g18/llm_dev.jsonl --db path/to/scratch.db                  # count + estimate only
    python scripts/eval_note_evidence.py --texts ... --out ... --db ... --confirm      # spend: call the LLM

``--texts`` is a JSON-lines file of ``{item_id, text, unit?, listing_id?, ...}`` (the gold set's
``texts_*.jsonl``). For each item it makes ONE reading through the logged choke point — the same
call the note job makes (``note_llm.extract``: strict schema, timeout 60 s, no SDK retries,
reasoning effort low, ledger step ``note-evidence``), with up to ``--attempts`` visible attempts
— and appends the RAW parsed output, before any gate, to ``--out``:

    {item_id, listing_id, unit, text_hash, prompt_version, prompt_digest, model, status, raw,
     error, attempts, at}

The evaluation replays these through ``gate_llm`` + ``reconcile`` at $0, so a gate fix never
needs a new call; a mismatch of ``prompt_version`` / ``prompt_digest`` / model forces a
re-record. Items already recorded with status 'ok' for the same text, prompt and model are
skipped (resumable, never paid twice). Every call is logged and ledgered in the EXPLICIT
``--db`` database (decision_log ``outbound_llm`` + ``api_usage``), never in the active dataset;
the script prints where it logged and the estimated spend. Without ``--confirm`` nothing is sent.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def load_texts(path):
    items = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get("text"), str):
                raise SystemExit(f"{path}:{n}: each line needs an object with a 'text'")
            row.setdefault("item_id", f"line{n}")
            items.append(row)
    return items


def recorded(path):
    """{(item_id, text_hash, prompt_version, model)} already recorded with status 'ok'."""
    done = set()
    p = Path(path)
    if not p.is_file():
        return done
    with open(p, encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("status") == "ok":
                done.add((r.get("item_id"), r.get("text_hash"), r.get("prompt_version"), r.get("model")))
    return done


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.strip().split("\n")[0])
    ap.add_argument("--texts", required=True, help="a texts_*.jsonl file of the gold set")
    ap.add_argument("--out", required=True, help="the JSON-lines file the raw outputs are appended to")
    ap.add_argument("--db", required=True, help="the Nest database the calls are logged and ledgered in")
    ap.add_argument("--model", default=None, help="override the database's llm_model setting")
    ap.add_argument("--limit", type=int, default=None, help="read at most N items")
    ap.add_argument("--attempts", type=int, default=2, help="visible attempts per item (default 2)")
    ap.add_argument("--confirm", action="store_true", help="ACTUALLY call the LLM (default: count + estimate)")
    args = ap.parse_args(argv)

    from nest import databases, db
    from nest.enrichment import note_evidence as ne
    from nest.enrichment import note_llm
    from nest.models import utcnow_iso
    from nest.repository import Repository
    from nest.sources import llm

    dbp = Path(args.db)
    if not databases.is_nest_database(dbp):
        raise SystemExit(f"{dbp} is not a readable Nest database (give an explicit scratch copy)")
    items = load_texts(args.texts)
    with db.pinned(dbp):
        repo = Repository()
        settings = dict(repo.get_settings())
        if args.model:
            settings[llm.MODEL_SETTING] = args.model
        provider = llm.get_provider(settings)
        model = note_llm.model_for(provider, settings)
        done = recorded(args.out)
        todo = [it for it in items
                if (it["item_id"], ne.text_hash(it["text"]), ne.PROMPT_VERSION, model) not in done]
        if args.limit is not None:
            todo = todo[:max(0, args.limit)]
        est = note_llm.estimate_cost([it["text"] for it in todo], model, settings)
        print(f"texts    : {args.texts} · {len(items)} item(s), {len(items) - len(todo)} already recorded")
        print(f"model    : {model} · prompt v{ne.PROMPT_VERSION} ({ne.prompt_digest()[:12]}) · "
              f"LLM key {'present' if provider.available(settings) else 'MISSING'}")
        print(f"to read  : {len(todo)} · ESTIMATED ${est['low']:.3f}-${est['high']:.3f}")
        print(f"logs to  : {dbp.resolve()} (decision_log outbound_llm + api_usage step 'note-evidence')")
        if not args.confirm:
            print("mode     : dry run — nothing was sent (pass --confirm)")
            return 0
        if not provider.available(settings):
            raise SystemExit("no LLM key (NEST_OPENAI_API_KEY or the database's secret setting): nothing sent")
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        ok = failed = 0
        with open(args.out, "a", encoding="utf-8") as out:
            for it in todo:
                outcome, n = None, 0
                for n in range(1, max(1, args.attempts) + 1):
                    outcome = note_llm.extract(provider, repo, it["text"], it.get("listing_id"), settings)
                    if outcome.ok or outcome.status in ("no_key", "empty"):
                        break
                    time.sleep(min(10, 2 * n))
                rec = {"item_id": it["item_id"], "listing_id": it.get("listing_id"), "unit": it.get("unit"),
                       "text_hash": ne.text_hash(it["text"]), "prompt_version": ne.PROMPT_VERSION,
                       "prompt_digest": ne.prompt_digest(), "model": outcome.model or model,
                       "status": outcome.status, "raw": outcome.raw, "error": outcome.error,
                       "attempts": n, "at": utcnow_iso()}
                out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                out.flush()
                ok += outcome.ok
                failed += not outcome.ok
                print(f"  {it['item_id']}: {outcome.status}"
                      + (f" ({len(outcome.raw.get('facts') or [])} facts)" if outcome.ok else f" — {outcome.error}"))
    print(f"result   : {ok} recorded · {failed} failed · raw outputs appended to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
