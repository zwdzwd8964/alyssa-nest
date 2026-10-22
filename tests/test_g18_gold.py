"""G18 §3.13 — the gold set: the rule half, the LLM half and the hybrid measured on real
descriptions (D17, D22).

The gold set lives locally in ``data_test/g18/`` (never committed, D22): ``texts_{dev,heldout}.jsonl``
(the descriptions with their listing's unit), ``gold_{dev,heldout}.jsonl`` (the adjudicated
labels, frozen after the Human's spot-check) and ``llm_outputs.jsonl`` (the LLM's RAW readings of
every text, recorded by ``scripts/eval_note_evidence.py`` with their prompt version, prompt digest
and model). The codebook the labels follow is committed as ``tests/fixtures/note_gold_codebook.md``.
These tests FAIL when the files are missing — or when no recorded output matches the current
``PROMPT_VERSION`` / prompt digest / model (§3.14: re-record, about $0.2); set
``NEST_SKIP_PRIVATE_GOLD=1`` to skip them on a machine without the local set.

Rules: each item is read exactly as production reads a description without an LLM: ``read_rules``
with the item's unit (the non-residential and other-unit gates, D25's unit floor) and then the
reconciler with no LLM reading — only an ACCEPTED decision is a produced fact.

Hybrid: the recorded raw output is replayed offline ($0, no network) exactly as production
re-gates a cached reading: ``gate_llm(text, raw, unit)`` and ``reconcile(rules, facts, "read")``
— a rule/LLM disagreement is a conflict (no fact), an LLM fact the rules did not see is accepted
with ``method='llm'`` (reported on its own line). "LLM alone" is the same gated output through the
reconciler with an EMPTY rule reading (the unit's D25 floor kept): what the LLM half would store
on its own.

Metric (§3.13): a produced fact is correct iff the gold holds the same value (numbers exactly, a
deposit in the same unit and quantity); a different value, or any value where the gold says
"unknown", is wrong; an abstention or silence only lowers recall.

Gates on the held-out split: rule precision >= 95% and HYBRID precision >= 95% over all scored
targets (natural light included; the table also shows its own line and the total without it);
zero wrong values on walk-up/elevator, laundry, cats and floor for both. A target with fewer than
3 gold facts is reported "unmeasured" (covered by the synthetic fixture). The dev split is
reported, and its must-catch facts (W4070, W4013) are asserted for the rules half and the hybrid.
Hybrid decisions on the recorded outputs are pinned next to RULES_VERSION (which covers the gates
and the reconciler, §3.14).
``G18_GOLD_REPORT=<path>`` also writes the per-target tables and the rules / LLM / hybrid
comparison to that file.

The held-out split was first read with the lexicon frozen at commit 2e6b51b (RULES_VERSION 2);
fixing a rule because of a held-out miss would make that split no longer held out.
"""
import hashlib
import json
import os
from pathlib import Path

import pytest

from nest.enrichment import note_evidence as ne
from nest.sources import llm

GOLD_DIR = Path(__file__).resolve().parent.parent / "data_test" / "g18"
LLM_OUTPUTS = GOLD_DIR / "llm_outputs.jsonl"
# The model the recorded outputs must come from: production's (the llm_model default; both
# datasets' setting). A different model is a different reader — re-record (§3.14).
GOLD_LLM_MODEL = llm.DEFAULT_MODEL
MODES = ("rules", "llm", "hybrid")
METHODS = ("rule", "rule+llm", "llm")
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
# Pinned at the lexicon freeze (commit 2e6b51b): dev, then held-out. v3 (VERIFY V5, negation
# forms + polarity guard): every reading and decision on both splits is identical to v2's; the
# digests moved only because a reading records its rules_version.
# v4 (VERIFY V6): again identical to v3 apart from the version stamp (checked by recomputing the
# v4 digests with RULES_VERSION forced to 3 -> the v3 pin).
# v5 (the bedroom-window fix): identical to v4 apart from the version stamp (same check: the v5
# digests with RULES_VERSION forced to 4 -> the v4 pin; no gold text says "bedroom has a window").
GOLD_RULES_PIN = (5, "e228e0277fac4ec60a3e862805010f81964be93d80d1c3d51d8908e7ab5ed822",
                  "024fb45ee0c1f8aa18c727d64dac047877ca5ad56cc9d09f93170a4e997da11f")
# The hybrid replay (gated LLM facts + decisions) on the recorded outputs: RULES_VERSION,
# PROMPT_VERSION, model, then the dev and held-out digests. Re-pin after a RULES_VERSION bump
# or a re-record.
# v3: the gated facts and hybrid decisions are unchanged (same digests as v2).
# v4: dev A237 subway 7 (LLM, scope "nearby") accepted, dev A438 subway 3 rule+llm (was a
# conflict), held-out A238's LLM-only bedroom window rejected (it was the hybrid's one error).
# v5: the gated facts and hybrid decisions are unchanged (same digests as v4).
GOLD_HYBRID_PIN = (5, 1, "gpt-5-mini",
                   "b2978942aa35924c65084ac251bf06e6e685d4088bf0ebf00999bc763b5cc105",
                   "3ec93a86f77bc691de61cd8dcdb37a41a44569ad416dcd0436cc166c437ef619")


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


def _missing(what: str) -> None:
    if os.environ.get(SKIP_ENV) == "1":
        pytest.skip(f"{what}; skipped by {SKIP_ENV}=1")
    pytest.fail(f"{what}. Record them (≈ $0.2): python scripts/eval_note_evidence.py --texts "
                f"data_test/g18/texts_<split>.jsonl --out {LLM_OUTPUTS.relative_to(GOLD_DIR.parent.parent)} "
                f"--db <a scratch copy of a Nest db> --confirm; or set {SKIP_ENV}=1 to skip.")


_RAW: dict = {}


def _llm_raw(split: str) -> dict:
    """{item_id: raw parsed LLM output} for one split, recorded under the CURRENT prompt version,
    prompt digest and model, for the item's current text (the newest such record wins). Fails
    loudly when the file is missing or any item has no matching record (§3.14)."""
    if split in _RAW:
        return _RAW[split]
    items = _load(split)
    if not LLM_OUTPUTS.is_file():
        _missing(f"the recorded LLM outputs are missing: {LLM_OUTPUTS}")
    want = (ne.PROMPT_VERSION, ne.prompt_digest(), GOLD_LLM_MODEL)
    current, seen = {}, {}
    for r in _rows(LLM_OUTPUTS):
        if r.get("status") != "ok" or not isinstance(r.get("raw"), dict):
            continue
        key = (r.get("prompt_version"), r.get("prompt_digest"), r.get("model"))
        seen.setdefault(r.get("item_id"), set()).add((key[0], (key[1] or "")[:12], key[2]))
        if key == want:
            current[(r.get("item_id"), r.get("text_hash"))] = r["raw"]
    out, stale = {}, []
    for t, _gold in items:
        raw = current.get((t["item_id"], ne.text_hash(t["text"])))
        if raw is None:
            stale.append(f"{t['item_id']} (recorded: {sorted(seen.get(t['item_id'], ())) or 'nothing'})")
        else:
            out[t["item_id"]] = raw
    if stale:
        _missing(f"{split}: no recorded LLM output for prompt v{ne.PROMPT_VERSION} "
                 f"({ne.prompt_digest()[:12]}) / {GOLD_LLM_MODEL} and the current text of "
                 f"{len(stale)} item(s): {', '.join(stale[:5])}{' …' if len(stale) > 5 else ''}")
    _RAW[split] = out
    return out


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


def decided(text: str, unit, raw, alone: bool = False) -> tuple:
    """(every decision {target: Decision}, reading, gated LLM facts) — production's re-gating of
    a cached raw output: ``gate_llm`` + ``reconcile(..., "read")``. ``alone`` reconciles against
    an EMPTY rule reading (the LLM half on its own; the unit's D25 floor still applies)."""
    if ne.source_excluded(None, text) is not None:
        return {}, None, []
    reading = ne.read_rules(text, unit or None)
    gated = ne.gate_llm(text, raw, unit or None)
    base = ne.RuleReading(text=text, unit_floor=reading.unit_floor) if alone else reading
    return ne.reconcile(base, gated, "read"), reading, gated


def produced_llm(text: str, unit, raw, alone: bool = False) -> tuple:
    """(facts {target: Decision}, reading) — the accepted hybrid (or LLM-alone) decisions."""
    decisions, reading, _gated = decided(text, unit, raw, alone)
    return {t: d for t, d in decisions.items() if t in GOLD_TARGETS and d.outcome == "accept"}, reading


def evaluate(split: str, mode: str = "rules") -> dict:
    """Per-target counts and every wrong fact / label mismatch for one split. ``mode``: 'rules'
    (no LLM), 'hybrid' (rules + the recorded LLM output) or 'llm' (the LLM output alone)."""
    assert mode in MODES, mode
    raws = _llm_raw(split) if mode != "rules" else {}
    per = {t: {"gold": 0, "pred": 0, "correct": 0, "wrong": 0} for t in GOLD_TARGETS}
    by_method = {m: {"pred": 0, "correct": 0, "wrong": 0} for m in METHODS}
    wrong, labels, gates, facts_by_item, conflicts = [], [], [], {}, []
    for item, gold in _load(split):
        if mode == "rules":
            facts, reading = produced(item["text"], item.get("unit"))
        else:
            decisions, reading, _gated = decided(item["text"], item.get("unit"),
                                                 raws[item["item_id"]], alone=mode == "llm")
            facts = {t: d for t, d in decisions.items()
                     if t in GOLD_TARGETS and d.outcome == "accept"}
            for t, d in sorted(decisions.items()):
                if t in GOLD_TARGETS and d.outcome == "conflict":
                    conflicts.append((item["item_id"], t, d.conflict, gold["facts"][t]["value"]))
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
            m = by_method.setdefault(d.method or "rule", {"pred": 0, "correct": 0, "wrong": 0})
            m["pred"] += 1
            # who read it: the rule id, "llm" for an LLM-only fact, "<rule id>+llm" when both
            src = d.rule or "llm"
            if d.method == "rule+llm":
                src += "+llm"
            if known and _same(d.value, g["value"]):
                per[t]["correct"] += 1
                m["correct"] += 1
                if bool(g.get("inferred")) != bool(d.inferred):
                    labels.append((item["item_id"], t, f"inferred gold={g.get('inferred')} read={d.inferred}"))
            else:
                per[t]["wrong"] += 1
                m["wrong"] += 1
                wrong.append((item["item_id"], t, d.value, g["value"], src, d.quote[:120]))
    return {"split": split, "mode": mode, "per": per, "wrong": wrong, "labels": labels,
            "gates": gates, "items": len(facts_by_item), "facts": facts_by_item,
            "by_method": by_method, "conflicts": conflicts}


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


_TITLES = {"rules": "rule half (rules-only decisions",
           "llm": "LLM alone (the recorded LLM output through the gates, no rule reading",
           "hybrid": "hybrid (rules + the recorded LLM output, gated and reconciled"}


def _versions(mode: str) -> str:
    v = f"RULES_VERSION {ne.RULES_VERSION}"
    if mode != "rules":
        v += f", prompt v{ne.PROMPT_VERSION}, {GOLD_LLM_MODEL}"
    return v


def report(res: dict) -> str:
    per = res["per"]
    mode = res.get("mode", "rules")
    lines = [f"G18 gold — {_TITLES[mode]}, {_versions(mode)}) — "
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
    if mode == "hybrid":
        for m in METHODS:
            c = res["by_method"].get(m) or {"pred": 0, "correct": 0, "wrong": 0}
            name = f"  method={m}" + (" (LLM only)" if m == "llm" else "")
            lines.append(f"{name:26} {_pct(_ratio(c['correct'], c['pred'])):>9} {'':>7} {'':>6} "
                         f"{c['pred']:>5} {c['correct']:>5} {c['wrong']:>5}")
    lines.append("wrong values: " + ("none" if not res["wrong"] else ""))
    for item_id, t, got, want, src, quote in res["wrong"]:
        lines.append(f"  {item_id} {t}: read {got!r} ({src}) vs gold {want!r} — {quote!r}")
    if mode != "rules":
        lines.append("conflicts (no fact stored): " + ("none" if not res["conflicts"] else ""))
        lines += [f"  {i} {t}: {why} — gold {want!r}" for i, t, why, want in res["conflicts"]]
    else:
        lines.append("listing-level gates differing from gold: " + ("none" if not res["gates"] else ""))
        lines += [f"  {i}: {why}" for i, why in res["gates"]]
    lines.append("inferred-label mismatches on correct facts: " + ("none" if not res["labels"] else ""))
    lines += [f"  {i} {t}: {why}" for i, t, why in res["labels"]]
    return "\n".join(lines)


def comparison(split: str) -> str:
    """Per target, rules vs LLM alone vs hybrid: precision, recall and right/pred/gold."""
    res = {m: _result(split, m) for m in MODES}
    head = f"{'target':26}" + "".join(f" {m + ' P':>9} {m + ' R':>9} {'r/p/g':>9}" for m in MODES)
    lines = [f"G18 gold — rules vs LLM alone vs hybrid — split '{split}', "
             f"{res['rules']['items']} items ({_versions('hybrid')})", head]

    def row(name, cs):
        return f"{name:26}" + "".join(
            f" {_pct(_ratio(c['correct'], c['pred'])):>9} {_pct(_ratio(c['correct'], c['gold'])):>9} "
            f"{'%d/%d/%d' % (c['correct'], c['pred'], c['gold']):>9}" for c in cs)

    for t in GOLD_TARGETS:
        lines.append(row(t, [res[m]["per"][t] for m in MODES]))
    for name, excl in (("ALL scored targets", ()), ("without good_light", SEPARATE)):
        lines.append(row(name, [totals(res[m]["per"], excl) for m in MODES]))
    c = res["hybrid"]["by_method"].get("llm") or {"pred": 0, "correct": 0, "wrong": 0}
    lines.append(f"hybrid facts read by the LLM only (method='llm'): {c['correct']}/{c['pred']} right"
                 + (f" ({_pct(_ratio(c['correct'], c['pred'])).strip()})" if c["pred"] else ""))
    return "\n".join(lines)


_RESULTS: dict = {}
_REPORTED: list = []


def _emit(text: str) -> None:
    print("\n" + text)
    out = os.environ.get(REPORT_ENV)
    if out:
        path = Path(out)
        path.parent.mkdir(parents=True, exist_ok=True)
        prior = path.read_text(encoding="utf-8") if path.is_file() and _REPORTED else ""
        path.write_text(prior + text + "\n\n", encoding="utf-8")
    _REPORTED.append(text)


def _result(split: str, mode: str = "rules") -> dict:
    if (split, mode) not in _RESULTS:
        _RESULTS[(split, mode)] = evaluate(split, mode)
        _emit(report(_RESULTS[(split, mode)]))
    return _RESULTS[(split, mode)]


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


def test_the_opt_out_survives_the_hermetic_conftest():
    """tests/conftest.py drops every NEST_* variable; the gold opt-out must be kept, else
    NEST_SKIP_PRIVATE_GOLD=1 never reaches these tests and a machine without the set fails."""
    import conftest

    assert SKIP_ENV in conftest.KEPT_ENV
    assert all(k.startswith("NEST_SKIP_") for k in conftest.KEPT_ENV)   # never a secret/config


# --- the hybrid: the recorded LLM outputs replayed through the gates and the reconciler ------- #
def test_recorded_llm_outputs_match_the_prompt_and_model():
    """§3.14: every gold text has a recorded output under the current PROMPT_VERSION, prompt
    digest and model; a prompt or model change fails here until it is re-recorded."""
    for split in SPLITS:
        raws = _llm_raw(split)
        assert set(raws) == {t["item_id"] for t, _ in _load(split)}
        assert all(isinstance(r.get("facts"), list) for r in raws.values())


def test_dev_hybrid_report_and_must_catch():
    """The dev split is reported; the must-catch facts survive the LLM's reading too (an LLM
    disagreement would turn them into conflicts and lose them)."""
    res = _result("dev", "hybrid")
    _result("dev", "llm")
    _emit(comparison("dev"))
    assert totals(res["per"])["pred"] > 0, "the hybrid produced no fact on the dev split"
    for item_id, want in MUST_CATCH.items():
        facts = res["facts"][item_id]
        for t, v in want.items():
            assert t in facts and _same(facts[t].value, v), (item_id, t, facts.get(t))


def test_heldout_hybrid_precision_gate():
    res = _result("heldout", "hybrid")
    _result("heldout", "llm")
    _emit(comparison("heldout"))
    s = totals(res["per"])
    assert s["pred"] > 0, "the hybrid produced no fact on the held-out split"
    assert s["precision"] >= PRECISION_GATE, (
        f"held-out hybrid precision {s['precision']:.3f} < {PRECISION_GATE}: " + report(res))


def test_heldout_hybrid_zero_wrong_on_walkup_laundry_cats_floor():
    res = _result("heldout", "hybrid")
    bad = [w for w in res["wrong"] if w[1] in ZERO_WRONG]
    assert not bad, f"hybrid: wrong values on a zero-wrong target: {bad}"


def hybrid_digest(split: str) -> str:
    """A digest of the gated LLM facts and the hybrid decisions on one split."""
    rows = []
    raws = _llm_raw(split)
    for t, _gold in _load(split):
        decisions, _reading, gated = decided(t["text"], t.get("unit"), raws[t["item_id"]])
        rows.append({"item": t["item_id"], "gated": [f.to_dict() for f in gated],
                     "decisions": {k: d.to_dict() for k, d in sorted(decisions.items())}})
    blob = json.dumps(rows, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def test_hybrid_outputs_on_the_gold_texts_are_pinned():
    """§3.14: RULES_VERSION covers the gates and the reconciler too, so the hybrid decisions on
    the recorded outputs change only with a RULES_VERSION bump (or a re-record) — then re-pin."""
    got = (ne.RULES_VERSION, ne.PROMPT_VERSION, GOLD_LLM_MODEL,
           *(hybrid_digest(split) for split in SPLITS))
    assert got == GOLD_HYBRID_PIN
