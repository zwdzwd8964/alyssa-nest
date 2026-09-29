"""G12 — cost-controlled vision at scale + the API spend monitor.

Load-bearing honesty: the pre-filter drops only PROVABLY-safe photos (byte-identical
re-uploads) and caps at K SOFTLY (farthest-point keeps the most-different; every drop is
deferred + logged with the kept photo it was nearest to; an undecodable photo is never
dropped; a listing never goes below its one photo). Cost figures are ESTIMATES (recorded
usage x a published-price table, never the real bill); the ledger is append-only and
re-priceable. The G10 boundary holds — none of this reaches scoring.
"""
import json

import pytest
from starlette.testclient import TestClient

from nest import config, costs, db
from nest.models import Listing
from nest.repository import Repository
from nest.scoring import get_engine
from nest.seed import default_preferences
from nest.vision import prefilter


@pytest.fixture
def client():
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    from nest.web.app import app

    with TestClient(app) as c:
        yield c


def _e(mid, dhash, ch=None, **kw):
    base = {"media_id": mid, "content_hash": ch or f"h{mid}", "dhash": dhash,
            "gray_std": 40, "min_dim": 800, "white_frac": 0.1}
    base.update(kw)
    return base


# --- pre-filter: lossless dedup + soft cap-K + coverage guard ----------------
def test_byte_identical_duplicates_collapse():
    entries = [_e(1, 0b0, ch="same"), _e(2, 0b1111, ch="same"), _e(3, 0b1010, ch="other")]
    keep, skipped = prefilter.select(entries, k=8)
    assert keep == [1, 3]                                     # the re-upload (2) dropped
    assert skipped == [{"media_id": 2, "reason": "byte_duplicate", "nearest_kept": 1}]


def test_cap_k_is_soft_deferred_and_keeps_the_most_different():
    # 5 distinct photos, one a clear outlier; cap to K=3 -> the outlier must survive
    outlier = (1 << 63) | 0xFF
    entries = [_e(1, 0b0001), _e(2, 0b0011), _e(3, 0b0111), _e(4, 0b0101), _e(5, outlier)]
    keep, skipped = prefilter.select(entries, k=3)
    assert len(keep) == 3 and 5 in keep                      # the visually-different shot is kept
    assert all(s["reason"] == "over_cap_deferred" for s in skipped)
    assert all(s["nearest_kept"] is not None for s in skipped)   # deferred, never a silent drop


def test_one_photo_listing_keeps_it_and_undecodable_never_dropped():
    assert prefilter.select([_e(1, 0b1)], k=8)[0] == [1]
    # 10 photos but K=2, and two are undecodable (dhash None) -> both undecodable kept
    entries = [_e(i, i) for i in range(1, 9)] + [_e(9, None), _e(10, None)]
    keep, _ = prefilter.select(entries, k=2)
    assert 9 in keep and 10 in keep                          # coverage guard: never drop the un-measurable


def test_perceptual_dedup_is_opt_in_off_by_default():
    near = [_e(1, 0b1100), _e(2, 0b1101)]                    # Hamming 1
    assert len(prefilter.select(near, k=8)[0]) == 2          # default: both kept (lossless only)
    keep, skipped = prefilter.select(near, k=8, perceptual_dedup=True, t=6)
    assert keep == [1] and skipped[0]["reason"] == "perceptual_duplicate"


# --- cost estimation + ledger (Track B) --------------------------------------
def test_estimate_cost_math():
    c = costs.estimate_cost("openai", "gpt-5-mini", tokens_in=1000, tokens_out=1000)
    rate = costs.PRICING["openai"]["gpt-5-mini"]
    assert c == round(rate["in_per_1k"] + rate["out_per_1k"], 6)
    assert costs.estimate_cost("google", "geocode", google_calls=3) == round(3 * costs.PRICING["google"]["geocode"], 6)


def test_record_usage_writes_row_with_estimate(repo):
    rid = costs.record_usage(repo, provider="openai", step="vision-analyze", model="gpt-5-mini",
                             tokens_in=800, tokens_out=2000, images=1, purpose="t")
    assert rid
    conn = db.connect()
    row = conn.execute("SELECT * FROM api_usage WHERE id=?", (rid,)).fetchone()
    conn.close()
    assert row["estimated_cost"] > 0 and row["tokens_out"] == 2000 and row["pricing_version"]


def test_dashboard_aggregates_and_reprice(repo):
    for _ in range(3):
        costs.record_usage(repo, provider="openai", step="vision-analyze", model="gpt-5-mini",
                           tokens_in=1000, tokens_out=1000)
    costs.record_usage(repo, provider="google", step="matrix", model="matrix", google_calls=1)
    conn = db.connect()
    d = costs.dashboard(conn)
    conn.close()
    assert d["total_calls"] == 4 and d["total_cost"] > 0
    assert {r["provider"] for r in d["by_provider"]} == {"openai", "google"}
    # re-price after doubling the mini output price -> estimate rises, tokens unchanged (append-only)
    repo.set_setting("pricing_overrides", {"openai": {"gpt-5-mini": {"in_per_1k": 0.00025, "out_per_1k": 0.004}}})
    costs.reprice(repo)
    conn = db.connect()
    d2 = costs.dashboard(conn, repo.get_settings())
    conn.close()
    assert d2["total_cost"] > d["total_cost"] and d2["total_calls"] == 4


def test_failed_but_billed_call_is_captured(repo):
    rid = costs.record_usage(repo, provider="openai", step="llm-enrich", model="gpt-5-mini",
                             tokens_in=500, tokens_out=0, status="error")
    conn = db.connect()
    row = conn.execute("SELECT status FROM api_usage WHERE id=?", (rid,)).fetchone()
    conn.close()
    assert row["status"] == "error"                          # a costly failure is not invisible


# --- usage is captured at the real choke-point (mock the client) -------------
def test_vision_choke_point_records_usage(repo, monkeypatch, tmp_path):
    class U:
        prompt_tokens = 900
        completion_tokens = 1500

    class FakeResp:
        class _c:
            class message:
                content = json.dumps({"room_type": "kitchen", "caption": "c", "features": [],
                                      "red_flags": [], "appeal": {"score": 50, "confidence": 0.5, "cues": []}})
        choices = [_c]
        usage = U

    class FakeClient:
        def __init__(self, **kw):
            pass

        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    return FakeResp

    import openai
    monkeypatch.setattr(openai, "OpenAI", FakeClient)
    repo.set_setting("secret_openai_api_key", "sk-x")
    from nest.vision.provider import OpenAIVisionProvider
    img = tmp_path / "x.webp"; img.write_bytes(b"bytes")
    OpenAIVisionProvider(repo.get_settings()).complete_vision(repo, "vision:test", [str(img)], "s", "u")
    conn = db.connect()
    row = conn.execute("SELECT * FROM api_usage WHERE step='vision-analyze' ORDER BY id DESC LIMIT 1").fetchone()
    conn.close()
    assert row and row["tokens_in"] == 900 and row["tokens_out"] == 1500 and row["estimated_cost"] > 0


# --- the boundary: G12 never touches scoring ---------------------------------
def test_prefilter_and_usage_do_not_change_scores(repo):
    for p in default_preferences():
        repo.upsert_preference(p)
    l = Listing(address="A", rent=2000, tenant_broker_fee=0, attributes={"has_bedroom_window": True})
    engine = get_engine("weighted_rule_v0")
    before = engine.score(l, repo.list_preferences(active_only=True), repo.get_settings()).total
    l.attributes = dict(l.attributes)
    l.attributes["vision_profile"] = {"vision_ledger_v1": {"analyzed_of_total": {"analyzed": 2, "total": 9}}}
    costs.record_usage(repo, provider="openai", step="vision-analyze", model="gpt-5-mini", tokens_in=100, tokens_out=100)
    after = engine.score(l, repo.list_preferences(active_only=True), repo.get_settings()).total
    assert after == before


def test_costs_dashboard_renders_labelled_estimate(client):
    r = client.get("/develop/costs")
    assert r.status_code == 200 and "estimated" in r.text and "actual bill" in r.text.lower()
