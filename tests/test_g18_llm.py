"""G18 S6 — the LLM half of reading descriptions and the background note job (§3.4, §3.5, §3.11).

Load-bearing (I2/I3/I5/I7): the choke point grows only additively (G8's call is unchanged) and
ledgers EVERY attempt (a failed one with zero tokens); the raw output is cached before the gates
under (text_hash, PROMPT_VERSION, model) and a failure is never cached; an LLM dissent vetoes a
rule value (adopt neither, D1); a string 'false' never scores as true; only a LIVE detail capture
queues a reading ('owed', durable), and start-up, a dataset switch, databases.prepare, the archive
backfill and a hub sync make ZERO LLM calls; a text re-captured while the model reads stores
nothing; automatic readings are capped per day; a running note job never blocks a capture, a
switch or an archive, and stops at the next listing once its dataset is no longer active.
"""
import importlib.util
import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nest import config, data_foundation as df, databases, db, services
from nest.enrichment import note_evidence as ne
from nest.enrichment import note_jobs, note_llm
from nest.models import utcnow_iso
from nest.sources import llm, se_detail

from test_g17 import HTML, ds  # noqa: F401  (fixture)
from test_g18_apply import URL, _add, _capture, _parse, _replay, _run, _seed

ROOT = Path(__file__).resolve().parents[1]
URL_B = "https://streeteasy.com/building/200-other-street-new_york/5e"
WALKUP = "6th floor walk up. No elevator. Cats allowed."


def _app():
    from nest.web.app import app
    return app


class FakeLLM:
    """A provider double: records every call (with its G18 keywords) and returns ``reply``
    (a dict, or ``reply(text)``); the first ``fail`` calls (-1: all) raise like a timeout."""

    name = "fake"

    def __init__(self, reply=None, *, fail=0, model="gpt-5-mini", on_call=None):
        self.reply, self.fail, self.model, self.on_call = reply, fail, model, on_call
        self.calls = []

    def available(self, settings=None):
        return True

    def model_name(self):
        return self.model

    def complete_json(self, repo, purpose, listing_id, system, user_text, schema, **kw):
        self.calls.append({"purpose": purpose, "listing_id": listing_id, "text": user_text, "kw": kw,
                           "schema": schema, "system": system})
        if self.on_call is not None:
            self.on_call(listing_id, user_text)
        if self.fail == -1 or len(self.calls) <= self.fail:
            raise llm.LLMCallFailed("error", "TimeoutError: the read timed out")
        r = self.reply(user_text) if callable(self.reply) else self.reply
        return json.loads(json.dumps(r if r is not None else {"facts": []}))


def F(target, value, quote, scope="this_unit"):
    return {"target": target, "value": value, "scope": scope, "quote": quote}


def _use(monkeypatch, fake):
    monkeypatch.setattr(llm, "get_provider", lambda s: fake)
    return fake


def _ne(lid):
    conn = db.connect()
    try:
        return json.loads(conn.execute("SELECT attributes FROM listings WHERE id = ?",
                                       (lid,)).fetchone()[0]).get("note_evidence") or {}
    finally:
        conn.close()


def _edit_llm(lid, **changes):
    conn = db.connect()
    try:
        attrs = json.loads(conn.execute("SELECT attributes FROM listings WHERE id = ?", (lid,)).fetchone()[0])
        attrs["note_evidence"]["llm"].update(changes)
        conn.execute("UPDATE listings SET attributes = ? WHERE id = ?", (json.dumps(attrs), lid))
        conn.commit()
    finally:
        conn.close()


def _past():
    return (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat(timespec="seconds")


def _usage(path=None):
    conn = sqlite3.connect(path or config.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM api_usage ORDER BY id")]
    finally:
        conn.close()


# --- (a) the choke point: additive keywords, a typed failure, every attempt ledgered ------------------
class _Client:
    """A stand-in for openai.OpenAI that records its constructor and create() keywords."""
    seen = {}

    def __init__(self, **kw):
        _Client.seen["init"] = kw
        if _Client.seen.get("boom"):
            raise RuntimeError("connection reset")

    class chat:
        class completions:
            @staticmethod
            def create(**kw):
                _Client.seen["create"] = kw

                class R:
                    class usage:
                        prompt_tokens, completion_tokens = 900, 700

                    class _c:
                        class message:
                            content = json.dumps({"facts": []})
                    choices = [_c]
                return R


def test_choke_point_passes_g18_keywords_only_when_given_and_ledgers_every_attempt(repo, monkeypatch):
    import openai
    monkeypatch.setattr(openai, "OpenAI", _Client)
    _Client.seen = {}
    repo.set_setting("secret_openai_api_key", "sk-test-not-real")
    prov = llm.OpenAIProvider(repo.get_settings())
    out = prov.complete_json(repo, ne.LLM_PURPOSE, 7, ne.SYSTEM_PROMPT, "No elevator.", ne.EXTRACT_SCHEMA,
                             timeout=60, max_retries=0, reasoning_effort="low", step="note-evidence",
                             raise_on_error=True)
    assert out == {"facts": []}
    assert _Client.seen["init"] == {"api_key": "sk-test-not-real", "timeout": 60, "max_retries": 0}
    assert _Client.seen["create"]["reasoning_effort"] == "low"
    # G8's call: none of the new keywords reach the client or the request
    _Client.seen = {}
    assert prov.complete_json(repo, "feature_extraction", 7, "s", "text", {}) == {"facts": []}
    assert _Client.seen["init"] == {"api_key": "sk-test-not-real"} and "reasoning_effort" not in _Client.seen["create"]
    # a request that raises: a typed failure (G18) / None (G8), each ledgered with zero tokens
    _Client.seen = {"boom": True}
    with pytest.raises(llm.LLMCallFailed) as err:
        prov.complete_json(repo, ne.LLM_PURPOSE, 7, "s", "text", {}, step="note-evidence", raise_on_error=True)
    assert err.value.kind == "error" and "RuntimeError" in err.value.message
    assert prov.complete_json(repo, "feature_extraction", 7, "s", "text", {}) is None
    rows = _usage()
    assert [(r["step"], r["status"]) for r in rows] == [("note-evidence", "ok"), ("llm-enrich", "ok"),
                                                        ("note-evidence", "failed"), ("llm-enrich", "failed")]
    assert rows[0]["tokens_in"] == 900 and rows[0]["tokens_out"] == 700 and rows[0]["estimated_cost"] > 0
    assert rows[2]["tokens_in"] == 0 and rows[2]["tokens_out"] == 0 and rows[2]["estimated_cost"] == 0
    sent = [d for d in repo.list_decisions() if d.event_type == "outbound_llm"]
    assert len(sent) == 4                                   # every attempt logged at send time (I3)
    assert all("sk-test-not-real" not in json.dumps(d.payload) for d in sent)
    # no key: a typed 'no_key' for G18, None for G8, and nothing ledgered
    nokey = llm.OpenAIProvider({})
    with pytest.raises(llm.LLMCallFailed) as e2:
        nokey.complete_json(None, ne.LLM_PURPOSE, 1, "s", "t", {}, raise_on_error=True)
    assert e2.value.kind == "no_key" and nokey.complete_json(None, "x", 1, "s", "t", {}) is None
    with pytest.raises(llm.LLMCallFailed):
        llm.NullLLMProvider().complete_json(None, "x", 1, "s", "t", {}, raise_on_error=True)
    assert len(_usage()) == 4


def test_the_costs_page_counts_failed_attempts_without_a_price(repo):
    from nest import costs
    costs.record_usage(repo, provider="openai", step="note-evidence", model="gpt-5-mini", status="failed")
    costs.record_usage(repo, provider="openai", step="note-evidence", model="gpt-5-mini",
                       tokens_in=1000, tokens_out=800)
    conn = db.connect()
    try:
        d = costs.dashboard(conn, repo.get_settings())
    finally:
        conn.close()
    assert d["failed"] == 1 and any(r["step"] == "note-evidence" and r["calls"] == 2 for r in d["by_step"])
    with TestClient(_app()) as c:
        assert "1 failed (cost unknown)" in c.get("/develop/costs", headers=HTML).text


# --- (b) extraction: the raw output before the gates, typed outcomes ------------------------------------
def test_extract_returns_the_raw_output_before_any_gate_and_types_its_failures(repo):
    raw = {"facts": [F("walkup_or_elevator", "elevator", "elevator", "building"),
                     F("not_a_target", "x", "nowhere")]}
    fake = FakeLLM(raw)
    out = note_llm.extract(fake, repo, "6th floor walk up. No elevator.", 3)
    assert out.ok and out.raw == raw and out.model == "gpt-5-mini" and out.called
    kw = fake.calls[0]["kw"]
    assert kw == {"timeout": 60, "max_retries": 0, "reasoning_effort": "low", "step": "note-evidence",
                  "raise_on_error": True}
    assert fake.calls[0]["schema"] is ne.EXTRACT_SCHEMA and fake.calls[0]["system"] == ne.SYSTEM_PROMPT
    assert note_llm.extract(FakeLLM(fail=-1), repo, "text", 3).status == "failed"
    assert note_llm.extract(FakeLLM({"nope": 1}), repo, "text", 3).status == "failed"     # not the schema
    assert note_llm.extract(FakeLLM({"facts": []}), repo, "text", 3).ok                   # empty = success

    class NoKey(FakeLLM):
        def available(self, settings=None):
            return False
    nk = NoKey({"facts": []})
    assert note_llm.extract(nk, repo, "text", 3).status == "no_key" and nk.calls == []
    assert note_llm.extract(fake, repo, "   ", 3).status == "empty"


# --- (c) the owed lifecycle, the cache, failures ---------------------------------------------------------
def test_only_a_live_capture_queues_a_reading_and_the_job_reads_it_once(repo, monkeypatch):
    _seed(repo)
    fake = _use(monkeypatch, FakeLLM({"facts": [F("walkup_or_elevator", "walkup", "No elevator."),
                                                F("floor", "6", "6th floor walk up")]}))
    l = _capture(repo, monkeypatch, description=WALKUP)
    st = _ne(l.id)["llm"]
    assert st == {"status": "owed", "text_hash": ne.text_hash(WALKUP)} and fake.calls == []   # no thread
    assert _ne(l.id)["facts"]["floor"]["badge"] == "LLM pending"
    tally = note_jobs.run_once(mode="auto")
    assert tally["read"] == 1 and len(fake.calls) == 1 and fake.calls[0]["listing_id"] == l.id
    st = _ne(l.id)["llm"]
    assert st["status"] == "read" and st["raw"] == fake.reply and st["model"] == "gpt-5-mini"
    assert st["prompt_version"] == ne.PROMPT_VERSION and st["text_hash"] == ne.text_hash(WALKUP)
    got = repo.get_listing(l.id)
    entry = got.attributes["derived"]["floor"]
    assert got.floor == 6 and entry["method"] == "rule+llm" and entry["model"] == "gpt-5-mini"
    assert entry["prompt_version"] == ne.PROMPT_VERSION
    assert repo.latest_score(l.id).blocked is True                         # rescored after the apply
    # the same text captured again: already read — nothing queued, no call
    _capture(repo, monkeypatch, description=WALKUP)
    assert _ne(l.id)["llm"]["status"] == "read"
    assert note_jobs.run_once(mode="auto")["calls"] == 0 and note_jobs.run_once(mode="maker")["calls"] == 0
    assert len(fake.calls) == 1
    # a re-capture with a CHANGED text queues the new text
    _capture(repo, monkeypatch, description="Elevator building. Laundry in building.")
    assert _ne(l.id)["llm"]["status"] == "owed"


def test_non_live_paths_never_queue_and_a_search_card_never_reads(repo, monkeypatch):
    _seed(repo)
    fake = _use(monkeypatch, FakeLLM({"facts": []}))
    res = _replay(monkeypatch, description=WALKUP)                       # the archive backfill's replay
    assert _ne(res["listing_id"])["llm"]["status"] == "not_read"
    lid = _add(repo, address="9 Notes Street", rent=2500, notes="Cats allowed. No elevator.")
    services.apply_evidence(repo, lid)                                   # a search-card / hub-pull pass
    assert _ne(lid)["llm"]["status"] == "not_read"
    assert note_jobs.run_once(mode="auto")["calls"] == 0 and fake.calls == []
    # the maker's button reads them all
    assert note_jobs.run_once(mode="maker")["read"] == 2 and len(fake.calls) == 2


def test_the_raw_output_is_cached_and_regated_at_zero_cost(repo, monkeypatch):
    _seed(repo)
    fake = _use(monkeypatch, FakeLLM({"facts": [F("cat_friendly", "true", "Cats allowed.")]}))
    l = _capture(repo, monkeypatch, description=WALKUP)
    note_jobs.run_once(mode="auto")
    assert len(fake.calls) == 1
    # a later pass (a rules bump, a rent change) re-gates the cached raw output: no call, nothing new
    assert _run(df.apply_note_evidence, l.id)["wrote"] is False
    assert note_llm.cache_hit(_ne(l.id)["llm"], ne.text_hash(WALKUP), "gpt-5-mini")
    assert not note_llm.cache_hit(_ne(l.id)["llm"], ne.text_hash(WALKUP), "gpt-5")    # the model is in the key
    # another model: counted as read with an earlier model; the maker's button re-reads it
    repo.set_setting(llm.MODEL_SETTING, "gpt-5")
    conn = db.connect()
    try:
        c = note_jobs.counts(conn, repo.get_settings())
    finally:
        conn.close()
    assert c["read_old"] == 1 and c["not_yet_read"] == 1
    fake.model = "gpt-5"
    assert note_jobs.run_once(mode="maker")["read"] == 1 and _ne(l.id)["llm"]["model"] == "gpt-5"


def test_a_failure_is_never_cached_backs_off_and_gives_up_after_three_attempts(repo, monkeypatch):
    _seed(repo)
    fake = _use(monkeypatch, FakeLLM({"facts": []}, fail=-1))
    l = _capture(repo, monkeypatch, description=WALKUP)
    assert note_jobs.run_once(mode="auto")["failed"] == 1
    st = _ne(l.id)["llm"]
    assert st["status"] == "owed" and st["attempts"] == 1 and "timed out" in st["error"]
    assert "raw" not in st and st["next_at"]                              # never cached
    assert repo.get_listing(l.id).floor == 6                              # the rules' reading stands
    assert note_jobs.run_once(mode="auto")["calls"] == 0                  # backing off: not due yet
    for n in (2, 3):
        _edit_llm(l.id, next_at=_past())
        assert note_jobs.run_once(mode="auto")["failed"] == 1
        assert _ne(l.id)["llm"]["attempts"] == n
    st = _ne(l.id)["llm"]
    assert st["status"] == "failed" and len(fake.calls) == 3
    assert _ne(l.id)["facts"]["floor"]["badge"] == "LLM failed"
    assert note_jobs.run_once(mode="auto")["calls"] == 0                  # no longer automatic
    conn = db.connect()
    try:
        c = note_jobs.counts(conn, repo.get_settings())
    finally:
        conn.close()
    assert c["failed"] == 1 and c["failures"][0]["id"] == l.id and c["failures"][0]["attempts"] == 3
    with TestClient(_app()) as client:
        page = client.get("/develop/notes", headers=HTML).text
    assert "reading failed, retry with the button above" in page
    fake.fail = 0                                                          # the maker's button retries
    assert note_jobs.run_once(mode="maker")["calls"] == 0                  # ... once its backoff passed
    _edit_llm(l.id, next_at=_past())
    assert note_jobs.run_once(mode="maker")["read"] == 1 and _ne(l.id)["llm"]["status"] == "read"
    rows = [r for r in _usage() if r["step"] == "note-evidence"]
    assert rows == []          # the fake provider bypasses the real ledger (covered by the choke-point test)


def test_a_failed_reread_keeps_the_earlier_reading(repo, monkeypatch):
    _seed(repo)
    fake = _use(monkeypatch, FakeLLM({"facts": [F("floor", "6", "6th floor walk up")]}))
    l = _capture(repo, monkeypatch, description=WALKUP)
    note_jobs.run_once(mode="auto")
    repo.set_setting(llm.MODEL_SETTING, "gpt-5")
    fake.model, fake.fail = "gpt-5", -1
    assert note_jobs.run_once(mode="maker")["failed"] == 1
    st = _ne(l.id)["llm"]
    assert st["status"] == "read" and st["model"] == "gpt-5-mini" and st["retry"]["attempts"] == 1
    assert repo.get_listing(l.id).attributes["derived"]["floor"]["method"] == "rule+llm"


# --- §3.4 gates and §3.5 dissent through the real write path ---------------------------------------------
def test_elevator_quoted_out_of_no_elevator_is_a_dissent_that_vetoes_the_rule(repo, monkeypatch):
    _seed(repo)
    text = "6th floor walk up. No elevator."
    facts = ne.gate_llm(text, {"facts": [F("walkup_or_elevator", "elevator", "elevator", "building")]})
    assert [(f.status, f.value) for f in facts] == [("dissent", "elevator")]
    assert facts[0].reason.startswith("polarity")
    _use(monkeypatch, FakeLLM({"facts": [F("walkup_or_elevator", "elevator", "elevator", "building")]}))
    l = _capture(repo, monkeypatch, description=text)
    assert repo.get_listing(l.id).walkup_or_elevator == "walkup"
    note_jobs.run_once(mode="auto")
    got = repo.get_listing(l.id)
    assert got.walkup_or_elevator == "unknown"                             # adopt neither (D1)
    assert "walkup_or_elevator" not in got.attributes.get("derived", {})
    rec = _ne(l.id)
    c = [x for x in rec["conflicts"] if x["target"] == "walkup_or_elevator"]
    assert c and c[0]["kind"] == "reading" and "LLM read" in c[0]["reason"]
    logs = [d for d in repo.list_decisions() if d.event_type == df.NOTE_EVENT and d.listing_id == l.id]
    assert any("disagreement" in d.summary for d in logs)


def test_typed_coercion_a_string_false_is_false_and_junk_is_rejected(repo, monkeypatch):
    _seed(repo)
    text = "No pets. Top floor of a four-story walk up."
    _use(monkeypatch, FakeLLM({"facts": [F("cat_friendly", "false", "No pets."),
                                         F("floor", "4", "Top floor of a four-story walk up."),
                                         F("dishwasher", "maybe", "No pets.")]}))
    l = _capture(repo, monkeypatch, description=text)
    assert repo.get_listing(l.id).floor is None                            # rules are silent on floor
    note_jobs.run_once(mode="auto")
    got = repo.get_listing(l.id)
    assert got.attributes["cat_friendly"] is False                         # never the truthy string "false"
    assert got.attributes["derived"]["cat_friendly"]["method"] == "rule+llm"
    assert got.floor == 4 and isinstance(got.floor, int)
    e = got.attributes["derived"]["floor"]
    assert e["method"] == "llm" and e["model"] == "gpt-5-mini" and e["prompt_version"] == ne.PROMPT_VERSION
    assert "dishwasher" not in got.attributes
    rej = [r for r in _ne(l.id)["rejected"] if r["target"] == "dishwasher"]
    assert rej and rej[0]["by"] == "llm" and "yes/no" in rej[0]["reason"]


def test_a_text_recaptured_while_the_model_reads_stores_nothing(repo, monkeypatch):
    _seed(repo)
    newer = "Elevator building. Laundry in building."

    def recapture(lid, text):
        conn = db.connect()
        try:
            df.apply_note_evidence(conn, lid, text=newer, live=True)
            conn.commit()
        finally:
            conn.close()
    fake = _use(monkeypatch, FakeLLM({"facts": [F("floor", "6", "6th floor walk up")]}, on_call=recapture))
    l = _capture(repo, monkeypatch, description=WALKUP)
    res = note_llm.read_listing(repo, l.id, fake, repo.get_settings(), auto=True)
    assert res["status"] == "text_changed" and res["called"]
    rec = _ne(l.id)
    assert rec["text"] == newer and rec["llm"] == {"status": "not_read", "text_hash": ne.text_hash(newer)}
    got = repo.get_listing(l.id)
    assert got.floor is None and got.walkup_or_elevator == "elevator"      # nothing from the stale reading


def test_the_daily_cap_logs_once_and_leaves_the_rest_owed(repo, monkeypatch):
    _seed(repo)
    fake = _use(monkeypatch, FakeLLM({"facts": []}))
    repo.set_setting(note_jobs.DAILY_CAP_SETTING, 1)
    a = _capture(repo, monkeypatch, description=WALKUP)
    b = _capture(repo, monkeypatch, url=URL_B, description="Cats allowed. Dishwasher.",
                 address="200 Other Street #5E")
    tally = note_jobs.run_once(mode="auto")
    assert tally["read"] == 1 and tally["stopped"] == "daily limit" and len(fake.calls) == 1
    assert _ne(a.id)["llm"]["status"] == "read" and _ne(b.id)["llm"]["status"] == "owed"
    assert note_jobs.run_once(mode="auto")["calls"] == 0
    caps = [d for d in repo.list_decisions() if d.summary.startswith("Daily limit reached")]
    assert len(caps) == 1 and caps[0].payload["cap"] == 1
    assert repo.get_settings()[note_jobs.AUTO_COUNT_SETTING]["count"] == 1
    assert note_jobs.run_once(mode="maker")["read"] == 1                  # the maker's button is not capped
    assert {note_jobs.DAILY_CAP_SETTING, note_jobs.AUTO_COUNT_SETTING} <= databases.PER_DATABASE_SETTINGS


def test_the_dataset_switch_off_long_texts_and_commercial_ads_are_never_sent(repo, monkeypatch):
    _seed(repo)
    fake = _use(monkeypatch, FakeLLM({"facts": []}))
    long_text = "No elevator. " + "Lovely home with tall ceilings and big closets. " * 90
    assert len(long_text) > note_llm.MAX_CHARS
    a = _capture(repo, monkeypatch, description=long_text)
    assert _ne(a.id)["llm"]["status"] == "not_read"                        # waits for the maker
    b = _capture(repo, monkeypatch, url=URL_B, description="Retail space for your business. Corner store.",
                 address="200 Other Street #5E")
    assert _ne(b.id).get("skipped")
    assert note_jobs.run_once(mode="auto")["calls"] == 0
    repo.set_setting(df.NOTE_LLM_SETTING, False)
    assert note_jobs.run_once(mode="maker")["calls"] == 0 and fake.calls == []
    assert note_jobs.mark_owed(repo, a.id, long_text) == "off"
    repo.set_setting(df.NOTE_LLM_SETTING, True)
    assert note_jobs.run_once(mode="maker")["read"] == 1 and fake.calls[0]["listing_id"] == a.id


def test_without_a_key_a_live_capture_reads_unavailable(repo, monkeypatch):
    _seed(repo)
    l = _capture(repo, monkeypatch, description=WALKUP)                  # the suite has no key
    assert _ne(l.id)["llm"]["status"] == "unavailable"
    assert _ne(l.id)["facts"]["floor"]["badge"] == "LLM unavailable"
    assert note_jobs.run_once(mode="maker")["calls"] == 0


def test_a_row_pulled_from_the_hub_is_never_owed_here(repo, monkeypatch):
    import nest.sources._http as http
    _seed(repo)
    fake = _use(monkeypatch, FakeLLM({"facts": []}))
    text = "6th floor walk up. No elevator."
    h = ne.text_hash(text)
    recs = []
    for i, st in enumerate(({"status": "owed", "text_hash": h},
                            {"status": "read", "text_hash": h, "prompt_version": ne.PROMPT_VERSION,
                             "model": "gpt-5-mini", "raw": {"facts": []}, "at": utcnow_iso()})):
        recs.append({"id": 20 + i, "url": f"https://streeteasy.com/building/2{i}-hub-street-new_york/3",
                     "address": f"2{i} Hub St #3", "rent": 3000.0, "source": "streeteasy", "notes": text,
                     "created_at": utcnow_iso(),
                     "attributes": {"note_evidence": {"text": text, "text_hash": h, "llm": st}}})
    monkeypatch.setattr(http, "get_json", lambda url, headers=None, timeout=12: {"listings": recs})
    services.pull_sync(repo, "https://hub.example", 0)
    owed = repo.get_listing_by_url(recs[0]["url"])
    read = repo.get_listing_by_url(recs[1]["url"])
    assert owed.attributes["note_evidence"]["llm"] == {"status": "not_read", "text_hash": h}
    assert read.attributes["note_evidence"]["llm"]["status"] == "read"      # a cached reading is kept
    assert note_jobs.run_once(mode="auto")["calls"] == 0 and fake.calls == []


# --- the rule: no LLM call on start-up, a switch, prepare, the backfill or a sync -------------------------
def test_no_llm_call_on_startup_prepare_backfill_or_sync(repo, monkeypatch, tmp_path):
    import nest.sources._http as http
    import nest.web.app as web

    class Raising(FakeLLM):
        def complete_json(self, *a, **k):
            self.calls.append(a)
            raise AssertionError("an LLM call on a non-live path")
    raising = _use(monkeypatch, Raising())

    def boom(*a, **k):
        raise AssertionError("an OpenAI call on a non-live path")
    monkeypatch.setattr(llm.OpenAIProvider, "complete_json", boom)
    monkeypatch.setattr(note_jobs, "AUTO_START", True)                    # even with automatic starts on
    _seed(repo)
    _replay(monkeypatch, description=WALKUP)
    _add(repo, address="9 Notes Street", rent=2500, notes="Cats allowed. No elevator. Dishwasher.")
    arch = tmp_path / "captures"
    arch.mkdir()
    (arch / "raw-1.json").write_text(json.dumps({"url": URL_B, "kind": "detail", "html": "<html></html>"}),
                                     encoding="utf-8")
    monkeypatch.setattr(web, "_ARCHIVE_DIR", arch)
    monkeypatch.setattr(se_detail, "parse_detail", _parse(description="Walk-up. Dishwasher. No pets.",
                                                          address="200 Other Street #5E"))
    with TestClient(_app()) as c:                                          # start-up (lifespan)
        assert c.post("/develop/backfill", follow_redirects=False).status_code == 303
        assert c.get("/develop/notes", headers=HTML).status_code == 200
        assert c.get("/preferences/databases", headers=HTML).status_code == 200
    databases.prepare(config.DB_PATH)
    rec = {"id": 7, "url": "https://streeteasy.com/building/11-hub-street-new_york/3", "address": "11 Hub St #3",
           "rent": 3000.0, "source": "streeteasy", "notes": "6th floor walk up. No elevator.",
           "attributes": {}, "created_at": utcnow_iso()}
    monkeypatch.setattr(http, "get_json", lambda url, headers=None, timeout=12: {"listings": [rec]})
    services.pull_sync(repo, "https://hub.example", 0)
    assert raising.calls == [] and note_jobs.status() is None
    conn = db.connect()
    try:
        c = note_jobs.counts(conn, repo.get_settings())
    finally:
        conn.close()
    assert c["owed"] == 0 and c["not_read"] >= 3                          # read only by the maker's button


# --- G17: a capture during an archive never waits; the job never blocks a switch --------------------------
def test_a_capture_during_an_archive_never_waits_for_the_dataset_lock(ds, monkeypatch):
    fake = _use(monkeypatch, FakeLLM({"facts": []}))
    monkeypatch.setattr(note_jobs, "AUTO_START", True)
    monkeypatch.setattr(se_detail, "parse_detail", _parse(description=WALKUP))
    started, release = threading.Event(), threading.Event()
    real = services.backup_database

    def slow(conn, label):
        if label.endswith("-archive"):
            started.set()
            release.wait(10)
        return real(conn, label)
    monkeypatch.setattr(services, "backup_database", slow)
    with TestClient(_app()) as c:
        ta = threading.Thread(target=lambda: c.post("/preferences/databases/archive",
                                                     data={"archive_label": "A", "new_label": "W"}))
        ta.start()
        assert started.wait(10)                                            # the archive holds the lock
        t0 = time.perf_counter()
        r = c.post("/capture", json={"url": URL, "title": "t", "kind": "detail", "html": "<html></html>"})
        took = time.perf_counter() - t0
        held = not release.is_set()
        release.set()
        ta.join(30)
    assert r.status_code == 200 and r.json()["ok"] and held and took < 3
    assert fake.calls == [] and note_jobs.status() is None                # busy: no job, the row stays owed
    conn = sqlite3.connect(config.DB_PATH)
    try:
        attrs = json.loads(conn.execute("SELECT attributes FROM listings WHERE url = ?", (URL,)).fetchone()[0])
    finally:
        conn.close()
    assert attrs["note_evidence"]["llm"]["status"] == "owed"
    assert databases.current_label() == "W"


def test_a_running_note_job_never_blocks_a_switch_and_stops_at_the_next_listing(ds, monkeypatch):
    entered, release = threading.Event(), threading.Event()

    def hold(lid, text):
        entered.set()
        release.wait(10)
    fake = _use(monkeypatch, FakeLLM({"facts": []}, on_call=hold))
    a = _capture(ds, monkeypatch, description=WALKUP)
    b = _capture(ds, monkeypatch, url=URL_B, description="Cats allowed. Dishwasher.",
                 address="200 Other Street #5E")
    main = db.active_path()
    other = databases.create_database("Working")
    ok, snap = note_jobs.start("auto")
    assert ok and snap["dataset"] == "Main" and entered.wait(10)
    with TestClient(_app()) as c:
        page = c.get("/preferences/databases", headers=HTML).text
    assert "The AI is reading listing descriptions on &ldquo;Main&rdquo;" in page
    assert "Use this one</button>" in page and "disabled" not in page.split("Use this one</button>")[0][-60:]
    out = databases.switch_database(other["id"])                          # never refused, never waits
    assert out["to"] == "Working"
    release.set()
    assert note_jobs.join(15)
    st = note_jobs.status()
    assert st["status"] == "stopped" and st["note"] == "dataset changed" and len(fake.calls) == 1
    with db.pinned(main):
        assert _ne(a.id)["llm"]["status"] == "read"                       # applied to ITS dataset
        assert _ne(b.id)["llm"]["status"] == "owed"                       # left for a later run


def test_a_capture_pokes_a_running_job_and_the_thread_drains_owed_rows(repo, monkeypatch):
    _seed(repo)
    fake = _use(monkeypatch, FakeLLM({"facts": []}))
    a = _capture(repo, monkeypatch, description=WALKUP)
    monkeypatch.setattr(note_jobs, "AUTO_START", True)
    b = _capture(repo, monkeypatch, url=URL_B, description="Cats allowed. Dishwasher.",
                 address="200 Other Street #5E")                          # starts the job (non-blocking)
    assert note_jobs.join(15)
    st = note_jobs.status()
    assert st["status"] == "done" and st["kind"] == "auto" and st["tally"]["read"] == 2
    assert {c["listing_id"] for c in fake.calls} == {a.id, b.id}
    assert st.get("closing") is None                       # private flags never reach the snapshot
    # a start while a job runs is refused as busy and pokes it (no second thread) ...
    with note_jobs._lock:
        note_jobs._job.update(status="running", closing=False, poke=False)
    try:
        assert note_jobs.start("auto", blocking=False) == (False, "busy") and note_jobs._job["poke"] is True
        # ... unless that job has already decided to end (closing): then a fresh job starts
        with note_jobs._lock:
            note_jobs._job.update(closing=True)
            closing_job = note_jobs._job
        ok, snap = note_jobs.start("auto", blocking=False)
        assert ok and note_jobs._job is not closing_job
    finally:
        with note_jobs._lock:
            closing_job["status"] = "done"
    assert note_jobs.join(15) and note_jobs.status()["tally"]["calls"] == 0   # nothing left to read


# --- (d) the maker's routes -----------------------------------------------------------------------------
NOTE_ROUTES = [("GET", "/develop/notes"), ("POST", "/develop/notes/read"), ("POST", "/develop/notes/stop"),
               ("GET", "/develop/notes/status")]


def test_the_note_routes_are_maker_only(repo):
    from nest.web import auth
    for key in NOTE_ROUTES:
        assert auth.ROUTE_POLICY[key] == auth.ADMIN, key
        assert auth.classify(*key) == auth.ADMIN, key


def test_the_maker_button_needs_a_confirm_then_reads_in_the_background(repo, monkeypatch):
    _seed(repo)
    fake = _use(monkeypatch, FakeLLM({"facts": []}))
    lid = _add(repo, address="9 Notes Street", rent=2500, notes="Cats allowed. No elevator.")
    services.apply_evidence(repo, lid)
    with TestClient(_app()) as c:
        page = c.get("/develop/notes", headers=HTML).text
        assert "Read descriptions (LLM)" in page and "1 description" in page and "estimated" in page
        r = c.post("/develop/notes/read", data={"count": "1"}, follow_redirects=False)
        assert r.status_code == 303 and "unconfirmed=1" in r.headers["location"] and fake.calls == []
        r = c.post("/develop/notes/read", data={"count": "1", "confirm": "1"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/develop/notes"
        assert note_jobs.join(15)
        assert c.get("/develop/notes/status").json()["status"] == "done"
    assert len(fake.calls) == 1 and _ne(lid)["llm"]["status"] == "read"
    runs = [d for d in repo.list_decisions() if d.summary.startswith("Read descriptions with the LLM")]
    assert len(runs) == 1 and runs[0].payload["read"] == 1


@pytest.mark.parametrize("why,flag", [("dataset-changed", "stale=1"), ("busy", "busy=1")])
def test_the_note_job_route_says_when_the_dataset_changed(ds, monkeypatch, why, flag):
    monkeypatch.setattr(note_jobs, "start", lambda *a, **k: (False, why))
    with TestClient(_app()) as c:
        r = c.post("/develop/notes/read", data={"confirm": "1", "count": "3"}, follow_redirects=False)
        assert r.status_code == 303 and flag in r.headers["location"]
        page = c.get(r.headers["location"], headers=HTML).text
    if why == "dataset-changed":
        assert "while this request was being sent, so no job was started" in page and "already running" not in page
    else:
        assert "already running" in page


def test_the_note_routes_refuse_a_page_from_another_dataset(ds):
    with TestClient(_app()) as c:
        for path in ("/develop/notes/read", "/develop/notes/stop"):
            r = c.post(path + "?_ds=some-other-dataset", data={"confirm": "1"},
                       headers={"accept": "application/json"})
            assert r.status_code == 409, path


# --- (e)/(f) the development scripts -------------------------------------------------------------------
def _script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_archive_run_script_refuses_the_active_dataset_and_needs_confirm(repo, monkeypatch, tmp_path, capsys):
    _seed(repo)
    fake = _use(monkeypatch, FakeLLM({"facts": []}))
    run = _script("run_note_evidence_dataset")
    with pytest.raises(SystemExit) as e:
        run.main(["--db", str(config.DB_PATH)])
    assert "ACTIVE" in str(e.value)
    lid = _add(repo, address="9 Notes Street", rent=2500, notes="Cats allowed. No elevator.")
    services.apply_evidence(repo, lid)
    copy = tmp_path / "copy.db"
    src = sqlite3.connect(config.DB_PATH)
    dst = sqlite3.connect(copy)
    src.backup(dst)
    src.close()
    dst.close()
    assert run.main(["--db", str(copy)]) == 0
    out = capsys.readouterr().out
    assert "to read  : 1 description(s)" in out and "dry run" in out and fake.calls == []
    assert run.main(["--db", str(copy), "--confirm"]) == 0
    assert len(fake.calls) == 1 and "result   : 1 read" in capsys.readouterr().out
    with db.pinned(copy):
        assert _ne(lid)["llm"]["status"] == "read"
    assert _ne(lid)["llm"]["status"] == "not_read"                        # the active file is untouched


def test_the_eval_script_records_raw_outputs_with_their_prompt_and_model(repo, monkeypatch, tmp_path):
    fake = _use(monkeypatch, FakeLLM(lambda t: {"facts": [F("floor", "6", "6th floor walk up")]}))
    texts = tmp_path / "texts.jsonl"
    texts.write_text("\n".join(json.dumps({"item_id": f"T{i}", "text": t, "unit": "4d"})
                               for i, t in enumerate([WALKUP, "Cats allowed."])), encoding="utf-8")
    out = tmp_path / "llm.jsonl"
    ev = _script("eval_note_evidence")
    args = ["--texts", str(texts), "--out", str(out), "--db", str(config.DB_PATH)]
    assert ev.main(args) == 0 and fake.calls == [] and not out.exists()   # no --confirm: nothing sent
    assert ev.main(args + ["--confirm"]) == 0 and len(fake.calls) == 2
    rows = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]
    assert [r["item_id"] for r in rows] == ["T0", "T1"]
    assert rows[0]["prompt_version"] == ne.PROMPT_VERSION and rows[0]["prompt_digest"] == ne.prompt_digest()
    assert rows[0]["model"] == "gpt-5-mini" and rows[0]["raw"]["facts"][0]["target"] == "floor"
    assert rows[0]["text_hash"] == ne.text_hash(WALKUP) and rows[0]["status"] == "ok"
    assert ev.main(args + ["--confirm"]) == 0 and len(fake.calls) == 2   # resumable: never paid twice
