"""G8 — the brain, phase 1: LLM adapter choke-point + grounded feature enrichment
(cache + grounding gate) + the eval harness.

The load-bearing honesty: every LLM call is logged (I3) and the key/full-text never leak;
ungrounded features are dropped to unknown (I2); extraction is cached so a re-score fires
ZERO LLM calls (deterministic + free); and the eval reports honestly, including "not
enough data" and "below baseline" (the humility test). The LLM never emits a score (I5) —
there is no scoring method on the adapter at all.
"""
import json

import pytest

from nest import config, services
from nest.enrichment import llm_features
from nest.models import Listing
from nest.repository import Repository
from nest.scoring import evaluation
from nest.seed import default_preferences
from nest.sources import llm


class FakeProvider:
    """A stand-in LLM provider so tests never hit OpenAI."""

    def __init__(self, features):
        self.features = features
        self.calls = 0

    def available(self, settings=None):
        return True

    def complete_json(self, repo, purpose, listing_id, system, text, schema):
        self.calls += 1
        return {"features": self.features}


def _listing(repo, **kw):
    l = Listing(**kw)
    l.id = repo.add_listing(l)
    services.score_and_store(repo, l, log=False)
    return l.id


def _seed_prefs(repo):
    for p in default_preferences():
        repo.upsert_preference(p)


# --- adapter: dormant + a single logged choke-point that never leaks the key ---
def test_provider_is_dormant_without_a_key():
    p = llm.get_provider({})
    assert p.name == "null" and p.available({}) is False
    # graceful degrade: the null provider's call is a no-op
    assert p.complete_json(None, "x", 1, "s", "u", {}) is None


def test_adapter_has_no_scoring_method():
    # I5: the LLM adapter can NEVER emit a ranking number — it only completes JSON.
    assert not hasattr(llm.OpenAIProvider, "score")
    assert not hasattr(llm.LLMProvider, "score")


def test_choke_point_logs_at_send_time_and_never_leaks_key(repo, monkeypatch):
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
    out = prov.complete_json(repo, "feature_extraction", 1, "sys", "some listing text", llm_features.EXTRACT_SCHEMA)
    assert out == {"features": []}
    logs = [d for d in repo.list_decisions() if d.event_type == "outbound_llm"]
    assert logs, "the call must be logged (I3 floor)"
    blob = json.dumps(logs[0].payload)
    assert "sk-secret-xyz" not in blob and "some listing text" not in blob   # key + full text never logged


def test_choke_point_logs_even_when_the_call_fails(repo, monkeypatch):
    import openai

    def boom(api_key=None):
        raise RuntimeError("api down")
    monkeypatch.setattr(openai, "OpenAI", boom)
    repo.set_setting("secret_openai_api_key", "sk-x")
    prov = llm.OpenAIProvider(repo.get_settings())
    out = prov.complete_json(repo, "feature_extraction", 1, "sys", "text", {})
    assert out is None                                    # graceful degrade, no crash
    assert any(d.event_type == "outbound_llm" for d in repo.list_decisions())   # logged before it failed


# --- grounding gate (I2): a feature with a quote not in the text is dropped ---
def test_grounding_gate_drops_ungrounded_features(repo):
    lid = _listing(repo, address="A", rent=2500, notes="Sunny south-facing 1BR, quiet block.")
    fake = FakeProvider([
        {"name": "natural_light", "value": 0.9, "confidence": 0.9, "source_quote": "Sunny south-facing 1BR"},
        {"name": "renovated", "value": 0.8, "confidence": 0.8, "source_quote": "marble spa bathroom"},   # NOT in text
        {"name": "quiet", "value": 0.8, "confidence": 0.7, "source_quote": "quiet block"},
    ])
    feats = llm_features.extract(fake, repo, repo.get_listing(lid))
    assert set(feats) == {"natural_light", "quiet"}       # ungrounded 'renovated' dropped to unknown


def test_extract_is_empty_without_text_or_key(repo):
    lid = _listing(repo, address="A", rent=2500)          # no notes/description -> no source text
    assert llm_features.extract(FakeProvider([]), repo, repo.get_listing(lid)) == {}
    # a listing WITH text but a dormant provider -> {}
    lid2 = _listing(repo, address="B", rent=2500, notes="Bright and quiet.")
    dormant = llm.NullLLMProvider()
    assert llm_features.extract(dormant, repo, repo.get_listing(lid2)) == {}


# --- cache + determinism: extraction runs once; re-score makes ZERO LLM calls ---
def test_enrichment_cached_and_rescore_fires_no_llm_calls(repo, monkeypatch):
    _seed_prefs(repo)
    lid = _listing(repo, address="A", rent=2500, notes="Sunny south-facing 1BR, quiet block.")
    fake = FakeProvider([{"name": "natural_light", "value": 0.9, "confidence": 0.9, "source_quote": "Sunny south-facing"}])
    monkeypatch.setattr(llm, "get_provider", lambda s: fake)

    r1 = services.enrich_listing_llm(repo, repo.get_listing(lid))
    assert r1["status"] == "extracted" and fake.calls == 1
    l = repo.get_listing(lid)
    assert l.attributes.get("llm_natural_light") == 0.9                       # namespaced, get_field-consumable
    assert l.attributes["llm_features"]["natural_light"]["source_quote"]       # inspectable provenance (I5)

    # same text -> cached, NO new call
    assert services.enrich_listing_llm(repo, repo.get_listing(lid))["status"] == "cached"
    assert fake.calls == 1

    # a full re-score must make ZERO new LLM calls (scores read cached features)
    services.rescore_all(repo, reason="test")
    assert fake.calls == 1

    # text change -> re-extraction (cache invalidated by the text hash)
    l = repo.get_listing(lid)
    l.notes = "A completely different description, bright and airy top floor."
    repo.update_listing(l)
    services.enrich_listing_llm(repo, repo.get_listing(lid))
    assert fake.calls == 2


def test_backfill_is_dormant_without_key(repo):
    _listing(repo, address="A", rent=2500, notes="Bright and quiet.")
    tally = services.backfill_llm(repo)
    assert tally["dormant"] >= 1 and tally["extracted"] == 0 and tally["features"] == 0


# --- eval harness: baseline always present + honest verdicts ---
def test_eval_is_honest_when_data_is_sparse(repo):
    _seed_prefs(repo)
    _listing(repo, address="liked1", rent=2500, is_no_fee=True, status="liked")
    _listing(repo, address="rej1", rent=3000, status="rejected")
    data = evaluation.replay(repo)
    assert "weighted_rule_v0" in [r["engine"] for r in data["rows"]]
    assert data["enough"] is False                        # 1 + 1 is not enough
    base = next(r for r in data["rows"] if r["engine"] == "weighted_rule_v0")
    assert base["verdict"] == "insufficient data"


# --- the winner engine: grounded_vibe_v1 (registered, degrades, LLM out of the total) ---
from nest.scoring import available_engines, get_engine   # noqa: E402


def _prefs_with_vibe(repo):
    for p in default_preferences():
        repo.upsert_preference(p)
    services.ensure_vibe_prefs(repo)
    return repo.list_preferences()


def _grounded(listing, feats, notes):
    listing.notes = notes                                # source_text must contain the quotes
    listing.attributes = dict(listing.attributes or {})
    listing.attributes["llm_features"] = {
        name: {"value": v, "confidence": c, "source_quote": q, "model": "gpt-5", "extracted_at": "now"}
        for name, (v, c, q) in feats.items()}
    return listing


def test_grounded_vibe_is_registered():
    assert "grounded_vibe_v1" in available_engines()


def test_grounded_vibe_degrades_byte_identical_without_features(repo):
    prefs = _prefs_with_vibe(repo)
    cfg = repo.get_settings()
    l = Listing(address="X", rent=3000, is_no_fee=True, tenant_broker_fee=0, laundry="in_unit",
                attributes={"has_bedroom_window": True})
    base = get_engine("weighted_rule_v0").score(l, prefs, cfg)
    vibe = get_engine("grounded_vibe_v1").score(l, prefs, cfg)
    assert abs(base.total - vibe.total) < 0.05           # no grounded features -> hard-only == baseline
    assert vibe.blocked == base.blocked


def test_vibe_prefs_are_inert_under_the_baseline(repo):
    # adding the vibe prefs must NOT change weighted_rule_v0 (it skips the 'vibe' mode)
    for p in default_preferences():
        repo.upsert_preference(p)
    cfg = repo.get_settings()
    l = Listing(address="X", rent=3000, is_no_fee=True, tenant_broker_fee=0, laundry="in_unit",
                attributes={"has_bedroom_window": True})
    before = get_engine("weighted_rule_v0").score(l, repo.list_preferences(), cfg).total
    services.ensure_vibe_prefs(repo)
    after = get_engine("weighted_rule_v0").score(l, repo.list_preferences(), cfg).total
    assert before == after


def test_grounded_vibe_is_directional_and_faithful(repo):
    prefs = _prefs_with_vibe(repo)
    cfg = repo.get_settings()
    base_l = Listing(address="X", rent=3000, is_no_fee=True, tenant_broker_fee=0, laundry="in_unit",
                     attributes={"has_bedroom_window": True})
    silent = get_engine("grounded_vibe_v1").score(base_l, prefs, cfg).total
    bright = get_engine("grounded_vibe_v1").score(
        _grounded(Listing(address="X", rent=3000, is_no_fee=True, tenant_broker_fee=0, laundry="in_unit",
                          attributes={"has_bedroom_window": True}),
                  {"natural_light": (1.0, 0.9, "sunny and bright"), "quiet": (0.9, 0.9, "quiet block")},
                  "A sunny and bright home on a quiet block."), prefs, cfg).total
    dark = get_engine("grounded_vibe_v1").score(
        _grounded(Listing(address="X", rent=3000, is_no_fee=True, tenant_broker_fee=0, laundry="in_unit",
                          attributes={"has_bedroom_window": True}),
                  {"natural_light": (0.05, 0.9, "dark north-facing")}, "A dark north-facing unit."), prefs, cfg).total
    assert dark < silent < bright                        # grounded-good > silent (abstains) > grounded-bad
    # the number decomposes line-by-line and no explanation contradicts it (faithful by construction)
    res = get_engine("grounded_vibe_v1").score(
        _grounded(Listing(address="X", rent=3000, is_no_fee=True, tenant_broker_fee=0, laundry="in_unit",
                          attributes={"has_bedroom_window": True}),
                  {"natural_light": (1.0, 0.9, "sunny and bright")}, "A sunny and bright home."), prefs, cfg)
    assert res.metrics["faithfulness_violations"] == 0
    assert abs(sum(res.metrics["contributions"].values()) - res.total) < 0.3


def test_grounded_vibe_gates_low_confidence_and_stale_quotes(repo):
    prefs = _prefs_with_vibe(repo)
    cfg = repo.get_settings()
    silent = get_engine("grounded_vibe_v1").score(
        Listing(address="X", rent=3000, is_no_fee=True, tenant_broker_fee=0, laundry="in_unit",
                attributes={"has_bedroom_window": True}), prefs, cfg).total
    # low confidence -> gated to unknown (== baseline)
    lc = get_engine("grounded_vibe_v1").score(
        _grounded(Listing(address="X", rent=3000, is_no_fee=True, tenant_broker_fee=0, laundry="in_unit",
                          attributes={"has_bedroom_window": True}),
                  {"natural_light": (1.0, 0.4, "sunny and bright")}, "A sunny and bright home."), prefs, cfg).total
    assert abs(lc - silent) < 0.05
    # a quote NOT in the text (stale cache) -> gated to unknown (== baseline)
    stale = get_engine("grounded_vibe_v1").score(
        _grounded(Listing(address="X", rent=3000, is_no_fee=True, tenant_broker_fee=0, laundry="in_unit",
                          attributes={"has_bedroom_window": True}),
                  {"natural_light": (1.0, 0.9, "marble spa bathroom")}, "A plain apartment."), prefs, cfg).total
    assert abs(stale - silent) < 0.05


def test_grounded_vibe_keeps_nyc_deal_breaker_blocking(repo):
    prefs = _prefs_with_vibe(repo)
    db = Listing(address="DB", rent=2500, floor=6, walkup_or_elevator="walkup",
                 attributes={"has_bedroom_window": True})
    res = get_engine("grounded_vibe_v1").score(db, prefs, repo.get_settings())
    assert res.blocked is True                           # 5th-floor walk-up deal-breaker still fires


def test_grounded_vibe_scoring_makes_zero_llm_calls(repo, monkeypatch):
    prefs = _prefs_with_vibe(repo)
    repo.set_setting("engine", "grounded_vibe_v1")
    lid = _listing(repo, address="X", rent=3000, is_no_fee=True, notes="A sunny and bright home.")
    l = repo.get_listing(lid)
    l.attributes = dict(l.attributes or {})
    l.attributes["llm_features"] = {"natural_light": {"value": 1.0, "confidence": 0.9,
                                    "source_quote": "sunny and bright", "model": "gpt-5", "extracted_at": "now"}}
    repo.update_listing(l)
    calls = {"n": 0}
    real = llm.get_provider
    def counting(settings):
        calls["n"] += 1
        return real(settings)
    monkeypatch.setattr(llm, "get_provider", counting)
    services.rescore_all(repo, reason="test")            # scores with the vibe engine active
    assert calls["n"] == 0                               # scoring reads cached features — no LLM calls


def test_ensure_vibe_prefs_is_idempotent(repo):
    a = services.ensure_vibe_prefs(repo)
    b = services.ensure_vibe_prefs(repo)
    assert a == 3 and b == 0
    keys = {p.key for p in repo.list_preferences()}
    assert {"vibe_light", "vibe_quiet", "vibe_renovated"} <= keys


def test_eval_concordance_ranks_likes_above_rejects(repo):
    _seed_prefs(repo)
    for i in range(2):
        _listing(repo, address=f"good{i}", rent=2500, is_no_fee=True, tenant_broker_fee=0,
                 laundry="in_unit", status="liked", attributes={"has_bedroom_window": True})
    for i in range(2):
        _listing(repo, address=f"bad{i}", rent=6000, is_no_fee=False, tenant_broker_fee=6000,
                 laundry="none", status="rejected", attributes={"has_bedroom_window": True})
    data = evaluation.replay(repo, engine_names=["weighted_rule_v0"])
    assert data["enough"] is True
    base = data["rows"][0]
    assert base["concordance"] is not None and base["concordance"] >= 0.75   # good clearly rank above bad
