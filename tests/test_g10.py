"""G10 — the vision engine: a GPT-5-vision module that turns the local photo archive
into grounded caption + structured features + a labelled appeal, behind a clean module
boundary + a Vision Lab, chosen by the director's hands-on test of 3 finalists.

Load-bearing honesty: every vision call is logged (outbound_vision) and the key/image
bytes never leak; no key -> the module no-ops (degrade); a broken response -> raw_only,
never a crash; inherently-inferential axes are forced to basis='inferred' and confidence
capped; results cache by image content-hash (each image analyzed once); per-image rolls
up to a listing profile with HONEST coverage gaps; and the HARD BOUNDARY holds — vision
data never changes a score, a ranking, or reaches any scorer input (the appeal score is
quarantined, I5).
"""
import json

import pytest

from nest import db, services
from nest.models import Listing
from nest.repository import Repository
from nest.scoring import get_engine
from nest.seed import default_preferences
from nest.vision import (available_vision_engines, get_vision_engine, analyze_listing)
from nest.vision import provider as vprovider
from nest.vision import store as vstore
from nest.vision import schema as vschema
from nest.vision import engines as vengines


# --- a fake vision provider (no real API in tests) ---------------------------
class FakeVisionProvider:
    name = "fake"
    model = "gpt-5-mini"

    def __init__(self, payload):
        self.payload = payload
        self.calls = 0
        self.text_calls = 0

    def available(self, settings=None):
        return True

    def complete_vision(self, repo, purpose, image_paths, system, user_text, schema=None,
                        listing_id=None, media_id=None, image_labels=None):
        self.calls += 1
        if repo is not None:
            from nest.models import DecisionLog
            repo.log_decision(DecisionLog(event_type="outbound_vision",
                                          summary=f"fake {purpose}", listing_id=listing_id,
                                          payload={"images": len(image_paths or []), "purpose": purpose}))
        return dict(self.payload)

    def complete_text(self, repo, purpose, system, user_text, listing_id=None, media_id=None):
        self.text_calls += 1
        return "a grounded caption from features"


def _prefs(repo):
    for p in default_preferences():
        repo.upsert_preference(p)


def _listing_with_photo(repo, tmp_path):
    l = Listing(address="A", rent=2500, is_no_fee=True)
    lid = repo.add_listing(l)
    img = tmp_path / "photo.webp"
    img.write_bytes(b"RIFF0000WEBPVP8 fake-bytes-for-hash")
    conn = db.connect()
    conn.execute("INSERT INTO listing_media (listing_id, source_url, variant, local_path, "
                 "download_status, created_at) VALUES (?,?,?,?,?,?)",
                 (lid, "http://x/p.webp", "gallery", str(img), "done", "now"))
    conn.commit(); conn.close()
    return lid


_CANNED = {"room_type": "kitchen", "caption": "a bright kitchen with stainless appliances",
           "features": [{"name": "appliances", "value": "stainless dishwasher", "basis": "observed",
                         "confidence": 0.95, "cue": "a dishwasher at center"},
                        {"name": "condition", "value": "renovated", "basis": "observed",
                         "confidence": 0.9, "cue": "new counters"}],
           "red_flags": [{"name": "cramped", "basis": "inferred", "confidence": 0.5, "cue": "tight"}],
           "appeal": {"score": 82, "confidence": 0.6, "cues": ["stainless", "bright"]}}


# --- adapter: logging + degrade + no-crash + no-leak -------------------------
def test_provider_dormant_without_key():
    p = vprovider.get_vision_provider({})
    assert p.name == "null" and p.available({}) is False
    assert p.complete_vision(None, "x", ["p"], "s", "u") is None


def test_choke_point_logs_and_never_leaks(repo, monkeypatch, tmp_path):
    class FakeResp:
        class _c:
            class message:
                content = json.dumps(_CANNED)
        choices = [_c]

    class FakeClient:
        def __init__(self, api_key=None, **kwargs):   # tolerate timeout/max_retries (freeze fix)
            self.key = api_key

        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    return FakeResp

    import openai
    monkeypatch.setattr(openai, "OpenAI", FakeClient)
    repo.set_setting("secret_openai_api_key", "sk-secret-vision")
    img = tmp_path / "x.webp"; img.write_bytes(b"webp-bytes")
    prov = vprovider.OpenAIVisionProvider(repo.get_settings())
    out = prov.complete_vision(repo, "vision:test", [str(img)], "sys", "user")
    assert out == _CANNED
    logs = [d for d in repo.list_decisions() if d.event_type == "outbound_vision"]
    assert logs and "sk-secret-vision" not in json.dumps(logs[0].payload)


def test_api_error_is_caught_no_crash(repo, monkeypatch, tmp_path):
    import openai

    def boom(api_key=None):
        raise RuntimeError("vision down")
    monkeypatch.setattr(openai, "OpenAI", boom)
    repo.set_setting("secret_openai_api_key", "sk-x")
    img = tmp_path / "x.webp"; img.write_bytes(b"b")
    assert vprovider.OpenAIVisionProvider(repo.get_settings()).complete_vision(repo, "p", [str(img)], "s", "u") is None
    assert any(d.event_type == "outbound_vision" for d in repo.list_decisions())


# --- grounding + universal corrections ---------------------------------------
def test_normalize_drops_malformed_and_defaults_humble():
    res = vschema.normalize_result({"room_type": "kitchen", "caption": "c",
                                    "features": [{"name": "x", "basis": "bogus"}, {"noname": 1}],
                                    "red_flags": [], "appeal": {"score": 50}}, media_id=3)
    assert res["parse_status"] == "analyzed" and len(res["features"]) == 1
    assert res["features"][0]["basis"] == "inferred"          # unknown basis -> humbler label
    assert vschema.normalize_result("junk", 4)["parse_status"] == "raw_only"


def test_apply_corrections_forces_inferred_and_caps():
    feats = [{"name": "condition", "value": "renovated", "basis": "observed", "confidence": 0.99, "cue": "c"},
             {"name": "appliances", "value": "stainless", "basis": "observed", "confidence": 0.99, "cue": "c"},
             {"name": "natural_light", "value": "bright", "basis": "observed", "confidence": 0.99, "cue": "c"}]
    vschema.apply_corrections(feats)
    assert feats[0]["basis"] == "inferred" and feats[0]["confidence"] <= 0.7    # judgment axis forced
    assert feats[1]["basis"] == "observed" and feats[1]["confidence"] <= 0.7    # material observed capped
    assert feats[2]["basis"] == "inferred"


# --- cache + aggregation -----------------------------------------------------
def test_analyze_caches_and_rescans_make_zero_calls(repo, monkeypatch, tmp_path):
    lid = _listing_with_photo(repo, tmp_path)
    fake = FakeVisionProvider(_CANNED)
    monkeypatch.setattr(vengines, "get_vision_provider", lambda s, model=None: fake)
    out = analyze_listing(repo, lid, engine_name="vision_baseline_v1", model="gpt-5-mini")
    assert out["calls_made"] == 1 and out["per_image"][0]["room_type"] == "kitchen"
    again = analyze_listing(repo, lid, engine_name="vision_baseline_v1", model="gpt-5-mini")
    assert again["calls_made"] == 0 and again["cached"] == 1      # image analyzed once (content-hash cache)


def test_aggregation_reports_honest_coverage_gaps(repo, monkeypatch, tmp_path):
    lid = _listing_with_photo(repo, tmp_path)
    fake = FakeVisionProvider(_CANNED)
    monkeypatch.setattr(vengines, "get_vision_provider", lambda s, model=None: fake)
    out = analyze_listing(repo, lid, engine_name="vision_baseline_v1", model="gpt-5-mini")
    prof = out["profile"]
    assert prof["rooms_covered"] == ["kitchen"]
    assert set(prof["coverage_gaps"]) == {"bathroom", "bedroom", "living_room"}   # honest gaps


def test_engines_registered():
    engs = available_vision_engines()
    for e in ("vision_baseline_v1", "vision_refuter_v1", "vision_ledger_v1", "vision_atlas_v1"):
        assert e in engs
    assert get_vision_engine("vision_atlas_v1").per_listing is True


# --- THE HARD BOUNDARY: vision never touches scoring/ranking (I5) -------------
def test_vision_data_never_changes_a_score(repo):
    _prefs(repo)
    l = Listing(address="B", rent=2500, is_no_fee=True, attributes={"has_bedroom_window": True})
    l.id = repo.add_listing(l)
    engine = get_engine("weighted_rule_v0")
    before = engine.score(l, repo.list_preferences(), repo.get_settings()).total
    # inject a glowing vision profile + appeal into attributes
    l.attributes = dict(l.attributes or {})
    l.attributes["vision_profile"] = {"vision_refuter_v1": {"appeal": 99, "highlights": ["gorgeous"]}}
    l.attributes["vision_appeal"] = 99
    after = engine.score(l, repo.list_preferences(), repo.get_settings()).total
    assert after == before                       # a pretty photo must not move the score


def test_scoring_source_never_reads_vision_or_appeal():
    """The appeal score is honor-system quarantined — assert no scoring module even
    references a vision_/appeal field (the open-note guard)."""
    import os
    from nest import scoring
    scdir = os.path.dirname(scoring.__file__)
    for fn in os.listdir(scdir):
        if fn.endswith(".py"):
            txt = open(os.path.join(scdir, fn), encoding="utf-8").read().lower()
            assert "vision_" not in txt and "appeal" not in txt, f"scorer {fn} references vision/appeal"
