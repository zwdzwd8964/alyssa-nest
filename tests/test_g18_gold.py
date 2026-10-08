"""G18 §3.13 — the gold set: the rule half measured on real descriptions (D17, D22).

The gold set lives locally in ``data_test/g18/`` (never committed, D22): ``texts_{dev,heldout}.jsonl``
(the descriptions with their listing's unit) and ``gold_{dev,heldout}.jsonl`` (the adjudicated
labels, frozen after the Human's spot-check). The codebook the labels follow is committed as
``tests/fixtures/note_gold_codebook.md``. These tests FAIL when the files are missing; set
``NEST_SKIP_PRIVATE_GOLD=1`` to skip them on a machine without the local set.

Each item is read exactly as production reads a description without an LLM: ``read_rules`` with
the item's unit (the non-residential and other-unit gates, D25's unit floor) and then the
reconciler with no LLM reading — only an ACCEPTED decision is a produced fact.

Metric (§3.13): a produced fact is correct iff the gold holds the same value (numbers exactly, a
deposit in the same unit and quantity); a different value, or any value where the gold says
"unknown", is wrong; an abstention or silence only lowers recall.

Gates on the held-out split: rule precision >= 95% over all scored targets (natural light
included; the table also shows its own line and the total without it); zero wrong values on
walk-up/elevator, laundry, cats and floor. A target with fewer than 3 gold facts is reported
"unmeasured" (covered by the synthetic fixture). The dev split is reported, and its must-catch
facts (W4070, W4013) are asserted. ``G18_GOLD_REPORT=<path>`` also writes the per-target table
to that file.

The held-out split was first read with the lexicon frozen at commit 2e6b51b (RULES_VERSION 2);
fixing a rule because of a held-out miss would make that split no longer held out.
"""
import json
import os
from pathlib import Path

import pytest

from nest.enrichment import note_evidence as ne

GOLD_DIR = Path(__file__).resolve().parent.parent / "data_test" / "g18"
SKIP_ENV = "NEST_SKIP_PRIVATE_GOLD"
REPORT_ENV = "G18_GOLD_REPORT"
SPLITS = ("dev", "heldout")
# The 13 scored targets the gold labels (codebook §4); display-only targets are not labelled.
GOLD_TARGETS = ("walkup_or_elevator", "floor", "laundry", "tenant_broker_fee", "application_fee",
                "security_deposit", "cat_friendly", "good_light", "dishwasher", "is_rent_stabilized",
                "has_bedroom_window", "ground_floor_busy_street", "subway_walk_min")
ZERO_WRONG = ("walkup_or_elevator", "laundry", "cat_friendly", "floor")
SEPARATE = ("good_light",)
MIN_GOLD = 3
PRECISION_GATE = 0.95
MUST_CATCH = {"W4070": {"laundry": "none", "walkup_or_elevator": "walkup", "cat_friendly": False},
              "W4013": {"walkup_or_elevator": "walkup", "floor": 6}}
# §3.14: the rule outputs on the real dev + held-out texts, pinned next to RULES_VERSION. A change
# in output without a RULES_VERSION bump fails here (on a machine that has the local set).
# Pinned at the lexicon freeze (commit 2e6b51b): dev, then held-out.
GOLD_RULES_PIN = (2, "f0666b447ffcd24902a1cd576512883203d9b2cb6caa6c1a4e937167f37c5511",
                  "30df0adbc6c6b8e4dea45e616e127d68e8bf6c846c984085d6da5bbe6a333adb")


def _rows(path: Path) -> list:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _load(split: str) -> list:
    """[(text item, gold item)] for one split, joined on item_id; fails loudly when missing."""
    texts, gold = GOLD_DIR / f"texts_{split}.jsonl", GOLD_DIR / f"gold_{split}.jsonl"
    missing = [str(p) for p in (texts, gold) if not p.is_file()]
    if missing:
        if os.environ.get(SKIP_ENV) == "1":
            pytest.skip(f"local gold set missing ({', '.join(missing)}); skipped by {SKIP_ENV}=1")
        pytest.fail(f"the local G18 gold set is missing: {', '.join(missing)}. It is never committed "
                    f"(D22); copy data_test/g18/ onto this machine, or set {SKIP_ENV}=1 to skip.")
    by_id = {g["item_id"]: g for g in _rows(gold)}
    items = _rows(texts)
    assert {t["item_id"] for t in items} == set(by_id), f"{split}: texts and gold list different items"
    return [(t, by_id[t["item_id"]]) for t in items]


def _same(a, b) -> bool:
    """Equal values: a bool only equals a bool, numbers compare as numbers (20 == 20.0), a
    deposit dict needs the same unit and quantity."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    num = (int, float)
    if isinstance(a, num) and isinstance(b, num):
        return float(a) == float(b)
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(_same(a[k], b[k]) for k in a)
    return a == b


def produced(text: str, unit) -> tuple:
    """(facts {target: Decision}, reading) — the rules-only decisions production stores."""
    if ne.source_excluded(None, text) is not None:
        return {}, None
    reading = ne.read_rules(text, unit or None)
    decisions = ne.reconcile(reading, None, "unavailable")
    return {t: d for t, d in decisions.items() if t in GOLD_TARGETS and d.outcome == "accept"}, reading


def evaluate(split: str) -> dict:
    """Per-target counts and every wrong fact / label mismatch for one split."""
    per = {t: {"gold": 0, "pred": 0, "correct": 0, "wrong": 0} for t in GOLD_TARGETS}
    wrong, labels, gates, facts_by_item = [], [], [], {}
    for item, gold in _load(split):
        facts, reading = produced(item["text"], item.get("unit"))
        facts_by_item[item["item_id"]] = facts
        g_skip = bool(gold.get("non_residential"))
        r_skip = bool(reading and reading.skipped)
        g_other = gold.get("other_unit")
        r_other = reading.other_unit if reading else None
        if g_skip != r_skip or bool(g_other) != bool(r_other):
            gates.append((item["item_id"], f"non_residential gold={g_skip} rules={r_skip}; "
                                           f"other_unit gold={g_other} rules={r_other}"))
        for t in GOLD_TARGETS:
            g = gold["facts"][t]
            known = g["value"] != "unknown"
            per[t]["gold"] += known
            d = facts.get(t)
            if d is None:
                continue
            per[t]["pred"] += 1
            if known and _same(d.value, g["value"]):
                per[t]["correct"] += 1
                if bool(g.get("inferred")) != bool(d.inferred):
                    labels.append((item["item_id"], t, f"inferred gold={g.get('inferred')} rules={d.inferred}"))
            else:
                per[t]["wrong"] += 1
                wrong.append((item["item_id"], t, d.value, g["value"], d.rule, d.quote[:120]))
    return {"split": split, "per": per, "wrong": wrong, "labels": labels, "gates": gates,
            "items": len(facts_by_item), "facts": facts_by_item}


def _ratio(a, b):
    return a / b if b else None


def _pct(x):
    return "   —  " if x is None else f"{x * 100:5.1f}%"


def totals(per: dict, exclude=()) -> dict:
    keys = [t for t in per if t not in exclude]
    out = {k: sum(per[t][k] for t in keys) for k in ("gold", "pred", "correct", "wrong")}
    out["precision"] = _ratio(out["correct"], out["pred"])
    out["recall"] = _ratio(out["correct"], out["gold"])
    return out


def report(res: dict) -> str:
    per = res["per"]
    lines = [f"G18 gold — rule half (rules-only decisions, RULES_VERSION {ne.RULES_VERSION}) — "
             f"split '{res['split']}', {res['items']} items",
             f"{'target':26} {'precision':>9} {'recall':>7} {'gold n':>6} {'pred':>5} {'right':>5} "
             f"{'wrong':>5}  note"]
    for t in GOLD_TARGETS:
        c = per[t]
        note = []
        if c["gold"] < MIN_GOLD:
            note.append("unmeasured — covered by synthetic fixtures")
        if t in SEPARATE:
            note.append("reported separately")
        if t in ZERO_WRONG:
            note.append("zero-wrong gate")
        lines.append(f"{t:26} {_pct(_ratio(c['correct'], c['pred'])):>9} "
                     f"{_pct(_ratio(c['correct'], c['gold'])):>7} {c['gold']:>6} {c['pred']:>5} "
                     f"{c['correct']:>5} {c['wrong']:>5}  {'; '.join(note)}")
    for name, excl in (("ALL scored targets", ()), ("without good_light", SEPARATE)):
        s = totals(per, excl)
        lines.append(f"{name:26} {_pct(s['precision']):>9} {_pct(s['recall']):>7} {s['gold']:>6} "
                     f"{s['pred']:>5} {s['correct']:>5} {s['wrong']:>5}")
    lines.append("wrong values: " + ("none" if not res["wrong"] else ""))
    for item_id, t, got, want, rule, quote in res["wrong"]:
        lines.append(f"  {item_id} {t}: rules {got!r} ({rule}) vs gold {want!r} — {quote!r}")
    lines.append("listing-level gates differing from gold: " + ("none" if not res["gates"] else ""))
    lines += [f"  {i}: {why}" for i, why in res["gates"]]
    lines.append("inferred-label mismatches on correct facts: " + ("none" if not res["labels"] else ""))
    lines += [f"  {i} {t}: {why}" for i, t, why in res["labels"]]
    return "\n".join(lines)


_RESULTS: dict = {}


def _result(split: str) -> dict:
    if split not in _RESULTS:
        _RESULTS[split] = evaluate(split)
        text = report(_RESULTS[split])
        print("\n" + text)
        out = os.environ.get(REPORT_ENV)
        if out:
            path = Path(out)
            path.parent.mkdir(parents=True, exist_ok=True)
            prior = path.read_text(encoding="utf-8") if path.is_file() and len(_RESULTS) > 1 else ""
            path.write_text(prior + text + "\n\n", encoding="utf-8")
    return _RESULTS[split]


def test_dev_split_report_and_must_catch():
    res = _result("dev")
    for item_id, want in MUST_CATCH.items():
        facts = res["facts"][item_id]
        for t, v in want.items():
            assert t in facts and _same(facts[t].value, v), (item_id, t, facts.get(t))


def test_heldout_rule_precision_gate():
    res = _result("heldout")
    s = totals(res["per"])
    assert s["pred"] > 0, "the rules produced no fact on the held-out split"
    assert s["precision"] >= PRECISION_GATE, (
        f"held-out rule precision {s['precision']:.3f} < {PRECISION_GATE}: " + report(res))


def test_heldout_zero_wrong_on_walkup_laundry_cats_floor():
    res = _result("heldout")
    bad = [w for w in res["wrong"] if w[1] in ZERO_WRONG]
    assert not bad, f"wrong values on a zero-wrong target: {bad}"


def test_rule_outputs_on_the_gold_texts_are_pinned():
    """§3.14: outputs on dev + held-out change only with a RULES_VERSION bump (then re-pin)."""
    digests = []
    for split in SPLITS:
        digests.append(ne.rules_digest([(t["text"], t.get("unit") or None) for t, _ in _load(split)]))
    assert (ne.RULES_VERSION, *digests) == GOLD_RULES_PIN
