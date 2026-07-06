"""G8 — the brain, phase 1: LLM adapter choke-point + grounded feature enrichment
(cache + grounding gate) + the lean_minimal_v1 engine + the two-strata eval harness.

Load-bearing honesty: every LLM call logged (I3) and the key/full-text never leak;
ungrounded features dropped (I2); extraction cached so a re-score fires ZERO LLM calls;
the LLM value is a BOOLEAN bucket and confidence is a GATE ONLY (never multiplied into a
point, I5); silence abstains (never penalized/diluted); the engine degrades byte-identical
to the baseline; and the eval reports honestly (the humility test), incl. 'insufficient data'.
"""
import json

import pytest

from nest import config, services
from nest.enrichment import llm_features
from nest.models import Listing
from nest.repository import Repository
from nest.scoring import available_engines, evaluation, get_engine
from nest.seed import default_preferences
from nest.sources import llm


class FakeProvider:
    def __init__(self, features):
        self.features = features
        self.calls = 0

    def available(self, settings=None):
        return True

    def complete_json(self, repo, purpose, listing_id, system, text, schema):
        self.calls += 1
        return {"features": self.features}


def _add(repo, **kw):
    l = Listing(**kw)
    l.id = repo.add_listing(l)
    services.score_and_store(repo, l, log=False)
    return l.id


def _prefs(repo):
    for p in default_preferences():
        repo.upsert_preference(p)
    return repo.list_preferences()


def _grounded(**feats):
    # feats: name -> (value, confidence, quote)
    return {n: {"value": v, "confidence": c, "source_quote": q, "model": "m", "extracted_at": "now"}
            for n, (v, c, q) in feats.items()}


# --- adapter -----------------------------------------------------------------
def test_provider_dormant_without_key_and_has_no_scoring_method():
    p = llm.get_provider({})
    assert p.name == "null" and p.available({}) is False and p.complete_json(None, "x", 1, "s", "u", {}) is None
    assert not hasattr(llm.OpenAIProvider, "score") and not hasattr(llm.LLMProvider, "score")   # I5: LLM can't score


def test_choke_point_logs_and_never_leaks_key(repo, monkeypatch):
    class FakeResp:
        class _c:
            class message:
                content = json.dumps({"features": []})
        choices = [_c]

    class FakeClient:
        def __init__(self, api_key=None):
            pass

        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    return FakeResp

    import openai
    monkeypatch.setattr(openai, "OpenAI", FakeClient)
    repo.set_setting("secret_openai_api_key", "sk-secret-xyz")
    prov = llm.OpenAIProvider(repo.get_settings())
    assert prov.available(repo.get_settings()) is True
    assert prov.complete_json(repo, "feature_extraction", 1, "sys", "some listing text", llm_features.EXTRACT_SCHEMA) == {"features": []}
    logs = [d for d in repo.list_decisions() if d.event_type == "outbound_llm"]
    assert logs
    blob = json.dumps(logs[0].payload)
    assert "sk-secret-xyz" not in blob and "some listing text" not in blob


def test_choke_point_logs_even_on_failure(repo, monkeypatch):
    import openai

    def boom(api_key=None):
        raise RuntimeError("down")
    monkeypatch.setattr(openai, "OpenAI", boom)
    repo.set_setting("secret_openai_api_key", "sk-x")
    assert llm.OpenAIProvider(repo.get_settings()).complete_json(repo, "feature_extraction", 1, "s", "t", {}) is None
    assert any(d.event_type == "outbound_llm" for d in repo.list_decisions())


# --- grounding + cache -------------------------------------------------------
def test_grounding_gate_drops_ungrounded(repo):
    lid = _add(repo, address="A", rent=2500, notes="Sunny south-facing 1BR, quiet block.")
    fake = FakeProvider([
        {"name": "natural_light", "value": 0.9, "confidence": 0.9, "source_quote": "Sunny south-facing 1BR"},
        {"name": "renovated", "value": 0.8, "confidence": 0.8, "source_quote": "marble spa bathroom"},   # NOT in text
        {"name": "quiet", "value": 0.85, "confidence": 0.8, "source_quote": "quiet block"},
    ])
    feats = llm_features.extract(fake, repo, repo.get_listing(lid))
    assert set(feats) == {"natural_light", "quiet"} and isinstance(feats["quiet"]["value"], float)


def test_enrichment_cached_and_rescore_fires_no_llm_calls(repo, monkeypatch):
    _prefs(repo)
    lid = _add(repo, address="A", rent=2500, notes="Sunny south-facing 1BR.")
    fake = FakeProvider([{"name": "natural_light", "value": 0.9, "confidence": 0.9, "source_quote": "Sunny south-facing"}])
    monkeypatch.setattr(llm, "get_provider", lambda s: fake)
    assert services.enrich_listing_llm(repo, repo.get_listing(lid))["status"] == "extracted" and fake.calls == 1
    assert repo.get_listing(lid).attributes["llm_features"]["natural_light"]["source_quote"]
    assert services.enrich_listing_llm(repo, repo.get_listing(lid))["status"] == "cached" and fake.calls == 1
    services.rescore_all(repo, reason="t")
    assert fake.calls == 1                                    # scoring reads cached features — no LLM calls
    l = repo.get_listing(lid); l.notes = "A totally different description now."; repo.update_listing(l)
    services.enrich_listing_llm(repo, repo.get_listing(lid))
    assert fake.calls == 2                                    # text change -> re-extract


def test_backfill_dormant_without_key(repo):
    _add(repo, address="A", rent=2500, notes="Bright and quiet.")
    tally = services.backfill_llm(repo)
    assert tally["dormant"] >= 1 and tally["extracted"] == 0


# --- the engine: lean_minimal_v1 --------------------------------------------
def _base(**kw):
    return Listing(address="X", rent=3000, is_no_fee=True, tenant_broker_fee=0, laundry="in_unit",
                   attributes={"has_bedroom_window": True}, **kw)


def _score(repo, listing, engine="lean_minimal_v1"):
    return get_engine(engine).score(listing, repo.list_preferences(), repo.get_settings())


def test_engine_registered_and_degrades_byte_identical(repo):
    _prefs(repo)
    l = _base()
    assert "lean_minimal_v1" in available_engines()
    assert _score(repo, l).total == _score(repo, l, "weighted_rule_v0").total   # no features -> baseline


def test_engine_is_directional_positive_silent_negative(repo):
    _prefs(repo)
    silent = _score(repo, _base()).total
    bright = _base(notes="A sunny and bright home on a quiet block.")
    bright.attributes["llm_features"] = _grounded(natural_light=(0.95, 0.9, "sunny and bright"), quiet=(0.9, 0.9, "quiet block"))
    dark = _base(notes="A dark north-facing studio.")
    dark.attributes["llm_features"] = _grounded(natural_light=(0.05, 0.9, "dark north-facing"))
    # Directional: a grounded-negative pulls the fit DOWN; a positive never lowers it (under
    # G11 honest masking the baseline can already sit at the 100 ceiling on its known dims, so
    # a positive stays at the ceiling rather than exceeding it — dark < bright still holds).
    assert _score(repo, dark).total < silent
    assert _score(repo, bright).total >= silent
    assert _score(repo, dark).total < _score(repo, bright).total


def test_engine_confidence_is_gate_only_never_scaled(repo):
    _prefs(repo)

    def total(conf):
        x = _base(notes="A sunny and bright home.")
        x.attributes["llm_features"] = _grounded(natural_light=(0.95, conf, "sunny and bright"))
        return _score(repo, x).total

    assert total(0.6) == total(0.99)                          # confidence NEVER multiplies a point (I5)
    assert total(0.5) == _score(repo, _base()).total          # below the gate -> abstains (== baseline)


def test_engine_abstains_on_deadband_value(repo):
    _prefs(repo)
    amb = _base(notes="An average apartment.")
    amb.attributes["llm_features"] = _grounded(natural_light=(0.5, 0.9, "average"))
    assert _score(repo, amb).total == _score(repo, _base()).total   # value in (0.4, 0.6) dead-band -> abstain


def test_engine_always_renders_the_soft_card_and_is_faithful(repo):
    _prefs(repo)
    l = _base(notes="A sunny and bright home.")
    l.attributes["llm_features"] = _grounded(natural_light=(0.95, 0.9, "sunny and bright"))
    res = _score(repo, l)
    assert sum(1 for d in res.breakdown if d.key.startswith("soft_")) == 3   # a row per axis, even abstainers
    assert res.metrics["faithfulness_violations"] == 0
    assert res.metrics["fact_subtotal"] is not None and "soft_provenance" in res.metrics


def test_engine_score_time_quote_reverify_fails_closed(repo):
    _prefs(repo)
    silent = _score(repo, _base()).total
    stale = _base(notes="A plain apartment.")   # the cached quote is NOT in this text
    stale.attributes["llm_features"] = _grounded(natural_light=(0.95, 0.9, "sunny and bright"))
    assert _score(repo, stale).total == silent   # grounding lost at score time -> abstains (fail closed)


def test_engine_keeps_nyc_deal_breaker_blocking(repo):
    _prefs(repo)
    db = Listing(address="DB", rent=2500, floor=6, walkup_or_elevator="walkup", attributes={"has_bedroom_window": True})
    assert _score(repo, db).blocked is True


def test_engine_scoring_makes_zero_llm_calls(repo, monkeypatch):
    _prefs(repo)
    repo.set_setting("engine", "lean_minimal_v1")
    lid = _add(repo, address="X", rent=3000, is_no_fee=True, notes="A sunny and bright home.")
    l = repo.get_listing(lid)
    l.attributes = dict(l.attributes or {})
    l.attributes["llm_features"] = _grounded(natural_light=(0.95, 0.9, "sunny and bright"))
    repo.update_listing(l)
    calls = {"n": 0}
    real = llm.get_provider
    monkeypatch.setattr(llm, "get_provider", lambda s: (calls.__setitem__("n", calls["n"] + 1), real(s))[1])
    services.rescore_all(repo, reason="t")
    assert calls["n"] == 0


# --- eval harness (two strata) ----------------------------------------------
def test_eval_is_honest_when_data_is_sparse(repo):
    _prefs(repo)
    _add(repo, address="liked1", rent=2500, is_no_fee=True, status="liked")
    data = evaluation.replay(repo)
    assert "lean_minimal_v1" in [r["engine"] for r in data["rows"]]
    assert data["enough"] is False                            # 1 pos, 0 neg
    lm = next(r for r in data["rows"] if r["engine"] == "lean_minimal_v1")
    assert lm["verdict"] == "insufficient data"


def test_eval_silent_pairs_are_exact_parity(repo):
    _prefs(repo)
    _add(repo, address="liked1", rent=2500, is_no_fee=True, status="liked")   # no features -> silent
    _add(repo, address="liked2", rent=2600, is_no_fee=True, status="saved")
    _add(repo, address="rej1", rent=4000, status="rejected")
    _add(repo, address="rej2", rent=4200, status="rejected")
    data = evaluation.replay(repo)
    lm = next(r for r in data["rows"] if r["engine"] == "lean_minimal_v1")
    assert lm["stratum_b_parity"] is True                     # silent listings match the baseline exactly
    assert data["contentful_pairs"] == 0                      # no grounded cues -> all pairs silent
