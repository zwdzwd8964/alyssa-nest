"""G20 — the deep reader (D30): one loop, two providers, a zoom tool, a spending cap, blind A / B in the lab.

No network: both providers are replaced by fakes that script the model's turns."""
import json
from types import SimpleNamespace as NS

import pytest
from PIL import Image

from nest.vision import deep_reader as dr
from nest.vision import label_lab as ll


def _lab(tmp_path, n=3, human=None):
    """A lab directory with one listing of ``n`` photos (batch t, listing 7) and one of 2 photos (listing 8);
    ``human`` = {key: human label} written as the Human's labels."""
    lab = tmp_path / "lab"
    (lab / "hires").mkdir(parents=True)
    items = []
    for lid, count, first in ((7, n, 100), (8, 2, 200)):
        photos = []
        for k in range(count):
            mid = first + k
            path = lab / "hires" / ("m%d.webp" % mid)
            Image.new("RGB", (1536, 1152), (40 * k, 120, 200)).save(path, "WEBP")
            photos.append({"media_id": mid, "local": str(path), "url": ""})
        for k, ph in enumerate(photos):
            items.append({"key": "t:%d" % ph["media_id"], "batch": "t", "media_id": ph["media_id"], "listing_id": lid,
                          "position": k, "image": {"local": ph["local"], "url": ""}, "ai": None,
                          "listing": {"listing_id": lid, "address": "1 Test St", "neighborhood": "Astoria",
                                      "bedrooms": 0, "rent": 1900, "description": "Sunny studio, 450 sq ft.",
                                      "photos": photos}})
    ll.write_manifest(lab, "t", items)
    for i, (key, h) in enumerate((human or {}).items()):
        with open(lab / ll.LABELS_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"key": key, "human": h, "saved_at": "2026-10-21T05:%02d:00Z" % i}) + "\n")
    return lab, ll.load_items(lab)


def _photo(n, **kw):
    p = {"photo": n, "photo_class": "unit_room", "rooms": ["studio_main"],
         "answers": [{"question": "room_in_full", "value": "most_of_room", "cue": "four walls"},
                     {"question": "natural_light", "value": "bright", "cue": "two large windows"},
                     {"question": "street", "value": "busy_avenue", "cue": "not asked for a room"}],
         "scores": dict({d: {"score": 3, "note": "n"} for d in ll.SCORE_DIMS},
                        light={"score": 4, "note": "two windows"}, finish={"score": 9, "note": "?"},
                        layout={"score": 0, "note": "cannot tell"}),
         "era": "prewar", "era_cue": "radiator", "area_m2": [25, 30], "area_basis": "a full bed",
         "evidence": "direct", "flags": ["wide_angle"], "panels": [], "description": "A bright studio.",
         "description_zh": "ZH", "verdict": "Fine for one.", "verdict_zh": "VZH", "note": ""}
    p.update(kw)
    return p


SUBMIT = {"listing": {"total_area_m2": [28, 34], "area_basis": "the bed; the text says 450 sq ft",
                      "building_era": "prewar", "era_cue": "cast-iron radiator", "finish": 3, "light": 4,
                      "verdict": "A bright small studio.", "verdict_zh": "LZH"}}


# --- fake Anthropic ---------------------------------------------------------------------------------------
class _Stream:
    def __init__(self, msg):
        self.msg = msg

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.msg


class FakeAnthropic:
    """Scripted turns: (tool calls, stop[, usage]) or an exception to raise. Each reply starts with a thinking
    block that must come back unchanged in the next request."""
    def __init__(self, turns):
        self.turns = list(turns)
        self.requests = []
        self.messages = self

    def stream(self, **kw):
        self.requests.append(json.loads(json.dumps(kw, default=lambda o: dict(vars(o)))))
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        blocks, stop = turn[0], turn[1]
        u = dict({"input_tokens": 1000, "output_tokens": 500, "cache_creation_input_tokens": 20000,
                  "cache_read_input_tokens": 0}, **(turn[2] if len(turn) > 2 else {}))
        content = [NS(type="thinking", thinking="", signature="sig%d" % len(self.requests))]
        content += [NS(type="tool_use", id="tu%d_%d" % (len(self.requests), i), name=n, input=inp)
                    for i, (n, inp) in enumerate(blocks)]
        return _Stream(NS(content=content, stop_reason=stop, usage=NS(**u)))


# --- fake OpenAI ------------------------------------------------------------------------------------------
class _Item(NS):
    def model_dump(self, exclude_none=True):
        return {k: v for k, v in vars(self).items() if v is not None}


class FakeOpenAI:
    def __init__(self, turns):
        self.turns = list(turns)
        self.requests = []
        self.responses = self

    def create(self, **kw):
        self.requests.append(json.loads(json.dumps(kw)))
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        calls, status = turn[0], turn[1]
        # the encrypted reasoning comes back only when it was asked for (store=False)
        enc = "enc%d" % len(self.requests) if "reasoning.encrypted_content" in (kw.get("include") or []) else None
        output = [_Item(type="reasoning", id="rs%d" % len(self.requests), encrypted_content=enc)]
        output += [_Item(type="function_call", call_id="c%d_%d" % (len(self.requests), i), name=n,
                         arguments=json.dumps(a)) for i, (n, a) in enumerate(calls)]
        u = dict({"input_tokens": 3000, "output_tokens": 800, "cached": 1000}, **(turn[2] if len(turn) > 2 else {}))
        usage = NS(input_tokens=u["input_tokens"], output_tokens=u["output_tokens"],
                   input_tokens_details=NS(cached_tokens=u["cached"]), output_tokens_details=NS(reasoning_tokens=300))
        return NS(output=output, status=status, usage=usage)


class Timeout(Exception):
    """A failure with no answer from the API (it may have been billed)."""


class Refused(Exception):
    status_code = 400


def _quiet(*a):
    pass


# --- the loop ---------------------------------------------------------------------------------------------
def test_claude_zooms_then_submits_and_the_reading_lands_in_the_lab(tmp_path):
    lab, items = _lab(tmp_path)
    fake = FakeAnthropic([
        ([("zoom", {"photo": 2, "box": [100, 100, 600, 500], "why": "the radiator"}),
          ("zoom", {"photo": 9, "box": [0, 0, 500, 500], "why": "nothing"})], "tool_use"),
        ([("submit_reading", dict(SUBMIT, photos=[_photo(1), _photo(2), _photo(3)]))], "tool_use")])
    out = dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(50), client=fake,
                          log=_quiet)
    assert out["status"] == "ok" and out["crops"] == 1 and out["rounds"] == 2 and out["missing"] == []
    # the second request carries both tool results in ONE user message: a crop image, and an error for PHOTO 9
    last = fake.requests[1]["messages"][-1]["content"]
    assert [b["type"] for b in last] == ["tool_result", "tool_result"]
    assert [c["type"] for c in last[0]["content"]] == ["text", "image"] and "is_error" not in last[0]
    assert last[1]["is_error"] is True and "no PHOTO 9" in last[1]["content"][0]["text"]
    # adaptive thinking, the effort, strict tools, the system prompt cached
    req = fake.requests[0]
    assert req["thinking"] == {"type": "adaptive"} and req["output_config"] == {"effort": dr.EFFORT}
    assert req["tools"][0]["strict"] is True and "strict" not in req["tools"][1]   # Anthropic: grammar too large
    assert req["system"][0]["cache_control"]
    scores = req["tools"][1]["input_schema"]["properties"]["photos"]["items"]["properties"]["scores"]
    assert scores["required"] == list(ll.SCORE_DIMS)                     # no dimension can be left out
    rows = dr.latest_readings(lab)
    assert set(rows) == {"t:100", "t:101", "t:102"}
    lab_ = rows["t:101"]["claude-opus-5-5"]["label"]
    assert lab_["judgments"]["scores"]["light"]["score"] == 4
    assert lab_["judgments"]["scores"]["finish"]["score"] is None          # 9 is off the scale: dropped
    assert lab_["judgments"]["scores"]["layout"]["score"] is None          # 0 = cannot judge
    assert "street" not in lab_["answers"] and lab_["cues"]["natural_light"] == "two large windows"
    assert rows["t:101"]["claude-opus-5-5"]["zooms"][0]["box"] == [100, 100, 600, 500]
    assert rows["t:100"]["claude-opus-5-5"]["zooms"] == []
    line = dr.latest_reader_listings(lab)[("t", 7)]["claude-opus-5-5"]
    assert line["submission"]["photos"][0]["scores"]["light"]["score"] == 4      # the model's own words, kept
    summ = line["summary"]
    assert summ["total_area_m2"] == [28.0, 34.0] and summ["building_era"] == "prewar" and summ["finish"] == 3
    # every call logged when sent and when done, with an estimated cost
    calls = dr._lines(lab, dr.CALLS_FILE)
    assert [c["event"] for c in calls] == ["send", "done", "send", "done"]
    assert calls[1]["cost_usd"] == pytest.approx((1000 * 4 + 500 * 20 + 20000 * 5) / 1e6)


def test_gpt_is_forced_to_submit_in_the_last_round_and_its_crops_follow_as_an_image_message(tmp_path):
    lab, items = _lab(tmp_path, n=2)
    zoom = ("zoom", {"photo": 1, "box": [0, 0, 400, 400], "why": "floor"})
    half = ([("submit_reading", dict(SUBMIT, photos=[_photo(1)]))], "completed")
    fake = FakeOpenAI([([zoom], "completed")] * dr.ZOOM_ROUNDS + [half, half])
    out = dr.read_listing(lab, items, "t", 7, "gpt-6-astra", run="r1", budget=dr.Budget(50), client=fake, log=_quiet)
    # PHOTO 2 was left out: sent back once, then the reading is kept with the gap recorded
    assert out["status"] == "kept_incomplete" and out["missing"] == ["t:101"]
    assert out["incomplete"] == ["PHOTO 2 is missing"]
    assert [r["tool_choice"] for r in fake.requests] == ["auto"] * dr.ZOOM_ROUNDS + [
        {"type": "function", "name": "submit_reading"}] * 2
    back = fake.requests[-1]["input"][-1]
    assert back["type"] == "function_call_output" and back["output"].startswith("ERROR: Not accepted: PHOTO 2")
    second = fake.requests[1]
    assert second["store"] is False and second["reasoning"] == {"effort": dr.EFFORT}
    tail = second["input"][-2:]
    assert tail[0]["type"] == "function_call_output" and "image follows" in tail[0]["output"]
    assert tail[1]["role"] == "user" and [c["type"] for c in tail[1]["content"]] == ["input_text", "input_image"]
    assert any(i.get("type") == "reasoning" for i in second["input"])     # the reasoning is carried forward
    # cached input is priced apart from fresh input
    done = [c for c in dr._lines(lab, dr.CALLS_FILE) if c["event"] == "done"][0]
    assert done["usage"] == {"in": 2000, "out": 800, "cache_write": 0, "cache_read": 1000}
    assert set(dr.latest_readings(lab)) == {"t:100"}


def test_the_cap_stops_the_run_before_a_call_that_could_pass_it(tmp_path):
    lab, items = _lab(tmp_path)
    fake = FakeAnthropic([])
    with pytest.raises(dr.SpendCapReached):
        dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(0.50), client=fake,
                        log=_quiet)
    assert fake.requests == [] and dr._lines(lab, dr.CALLS_FILE) == []      # nothing sent, nothing logged


def test_a_reader_that_never_submits_stops_and_saves_nothing(tmp_path):
    lab, items = _lab(tmp_path)
    zoom = ("zoom", {"photo": 1, "box": [0, 0, 500, 500], "why": "again"})
    fake = FakeAnthropic([([zoom], "tool_use")] * 10)
    out = dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(50), client=fake,
                          log=_quiet)
    assert out["status"] == "no_submission" and out["rounds"] == dr.ZOOM_ROUNDS + 3
    assert out["crops"] == dr.ZOOM_ROUNDS                                  # no crop once the zoom rounds are over
    assert dr.latest_readings(lab) == {} and dr.latest_reader_listings(lab) == {}
    nudge = fake.requests[dr.ZOOM_ROUNDS]["messages"][-1]["content"][-1]
    assert nudge["type"] == "text" and "submit_reading now" in nudge["text"]


def test_an_api_error_is_recorded_and_the_run_goes_on(tmp_path):
    lab, items = _lab(tmp_path)

    budget = dr.Budget(50)
    out = dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=budget,
                          client=FakeAnthropic([Timeout("read timed out")]), log=_quiet)
    assert out["status"] == "error"
    calls = dr._lines(lab, dr.CALLS_FILE)
    assert [c["event"] for c in calls] == ["send", "error"]
    # no answer: it may have been billed, so the cap is charged its worst case, shown as unknown
    assert budget.spent == pytest.approx(calls[0]["worst_usd"]) and calls[1]["cost_known"] is False
    assert dr.spend(lab)["r1"]["claude-opus-5-5"] == {"known": 0.0, "unknown_max": round(calls[0]["worst_usd"], 4)}
    # a request the API refused (4xx) generated nothing: it costs nothing
    budget2 = dr.Budget(50)
    dr.read_listing(lab, items, "t", 8, "claude-opus-5-5", run="r2", budget=budget2,
                    client=FakeAnthropic([Refused("invalid_request_error")]), log=_quiet)
    assert budget2.spent == 0.0 and dr.spend(lab)["r2"]["claude-opus-5-5"] == {"known": 0.0, "unknown_max": 0.0}


# --- the examples: the Human's own words, never from the listing being read ----------------------------------
def test_examples_are_the_humans_own_descriptions_of_other_listings(tmp_path):
    human = {"t:200": {"photo_class": "unit_room", "rooms": ["kitchen"], "answers": {}, "description": "W1",
                       "touched": ["description"]},
             "t:201": {"photo_class": "unit_room", "rooms": ["bathroom"], "answers": {}, "description": "accepted",
                       "touched": []},
             "t:100": {"photo_class": "unit_room", "rooms": ["studio_main"], "answers": {}, "description": "W2",
                       "touched": ["description"]}}
    lab, items = _lab(tmp_path, human=human)
    for_7 = dr.human_examples(lab, items, ("t", 7))
    assert [i["key"] for i, _ in for_7] == ["t:200"]                       # not its own photo, not an accepted text
    assert [i["key"] for i, _ in dr.human_examples(lab, items, ("t", 8))] == ["t:100"]
    parts = dr.example_parts(for_7)
    assert parts[1] == ("text", "EXAMPLE 1") and parts[2][0] == "image" and "W1" in parts[3][1]


def test_the_prompt_carries_the_handbook_the_contract_and_the_listing_facts(tmp_path):
    text = dr.system_text()
    assert "Dare to judge" in text and "THE LABELING HANDBOOK" in text and "SPLIT into panels" in text
    assert "LARGEST panel" not in text and "Confidence is a word" not in text
    for dim in ll.SCORE_DIMS:
        assert "- %s (" % dim in text
    lab, items = _lab(tmp_path)
    parts = dr.listing_parts(dr.listing_items(items, "t", 7))
    assert "Rent: $1900" in parts[0][1] and "(a studio)" in parts[0][1] and "450 sq ft" in parts[0][1]
    assert [p[1] for p in parts if p[0] == "text"][1:] == ["PHOTO 1", "PHOTO 2", "PHOTO 3"]


def test_crop_clamps_and_refuses_an_empty_box(tmp_path):
    lab, items = _lab(tmp_path)
    data, used = dr.crop(items[0]["image"]["local"], [-50, 900, 300, 1200])
    assert used == [0, 900, 300, 1000] and data[:2] == b"\xff\xd8"
    with pytest.raises(ValueError):
        dr.crop(items[0]["image"]["local"], [10, 10, 15, 400])
    with pytest.raises(ValueError):
        dr.crop(items[0]["image"]["local"], ["a"])


# --- blind A / B ------------------------------------------------------------------------------------------
def test_blind_sides_are_stable_shuffled_and_hidden_until_revealed(tmp_path):
    lab, items = _lab(tmp_path)
    models = ["gpt-6-astra", "claude-opus-5-5"]
    pairs = [dr.blind_pair(lab, "t:%d" % k, models) for k in range(40)]
    assert pairs[0] == dr.blind_pair(lab, "t:0", list(reversed(models)))   # stable
    assert {p["A"] for p in pairs} == set(models)                          # both sides used
    assert dr.blind_pair(lab, "t:0", models[:1]) is None
    _read_both(lab, items)
    pair, recs, ids = dr.current_pair(lab, "t:100")
    pair1, _r1, ids1 = dr.current_pair(lab, "t:101")
    dr.save_vote(lab, "t:100", "A", "A saw the radiator", pair, ids, blind=True)
    dr.save_vote(lab, "t:101", "both_poor", "", pair1, ids1, blind=True)
    dr.save_vote(lab, "t:100", "B", "changed my mind", pair, ids, blind=True)    # the newest vote counts
    with pytest.raises(ll.LabError):
        dr.save_vote(lab, "t:102", "C", "", pair, ids, blind=True)
    t = dr.tally(lab)
    assert t["n"] == 2 and t["both_poor"] == 1
    assert t["models"] == {} and t["hidden"] == 1                           # no name before the reveal
    assert not dr.revealed(lab) and dr.unrevealed_pairs(lab) == 3
    dr.reveal(lab)
    t = dr.tally(lab)
    assert dr.revealed(lab) and t["n"] == 2 and dr.unrevealed_pairs(lab) == 0
    assert t["models"][pair["B"]]["won"] == 1 and t["models"][pair["A"]]["lost"] == 1


def test_readings_are_scored_only_on_what_the_human_set_themselves(tmp_path):
    human = {"t:100": {"photo_class": "unit_room", "rooms": ["studio_main"], "description": "x",
                       "touched": ["description", "q_natural_light"],
                       "answers": {"room_in_full": "most_of_room", "natural_light": "moderate",
                                   "bedroom_window": "skip"}},
             "t:101": {"photo_class": "exterior", "rooms": [], "room": "none", "description": "y",
                       "touched": ["class"], "answers": {}}}
    lab, items = _lab(tmp_path, human=human)
    sub = dict(SUBMIT, photos=[_photo(1), _photo(2, photo_class="exterior", rooms=[], answers=[]), _photo(3)])
    fake = FakeAnthropic([([("submit_reading", sub)], "tool_use")])
    dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(50), client=fake, log=_quiet)
    agree = dr.truth_agreement(lab)["claude-opus-5-5"]
    assert agree["photos"] == 2
    # the Human set natural_light (the reader says bright: a miss) and the exterior's class (a hit, rooms none = [])
    assert agree["mine"] == {"class": [1, 1], "rooms": [1, 1], "answers": [0, 1]}
    # room_in_full was the pre-fill they kept: counted apart, never as theirs
    assert agree["kept"] == {"class": [1, 1], "rooms": [1, 1], "answers": [1, 1]}
    assert dr.spend(lab)["r1"]["claude-opus-5-5"]["known"] > 0


def test_a_label_saved_after_the_reading_is_not_ground_truth_for_it(tmp_path):
    lab, items = _lab(tmp_path)
    fake = FakeAnthropic([([("submit_reading", dict(SUBMIT, photos=[_photo(1), _photo(2), _photo(3)]))],
                           "tool_use")])
    dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(50), client=fake, log=_quiet)
    with open(lab / ll.LABELS_FILE, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"key": "t:100", "saved_at": "2999-01-01T00:00:00Z",
                             "human": {"photo_class": "unit_room", "rooms": ["studio_main"], "touched": ["class"],
                                       "answers": {}, "description": "after"}}) + "\n")
    assert dr.truth_agreement(lab) == {}


# --- the lab page -----------------------------------------------------------------------------------------
TEXT = {"claude-opus-5-5": "Text one.", "gpt-6-astra": "Text two."}     # neutral: no model name in the fixture
VERDICT = {"claude-opus-5-5": "Verdict one.", "gpt-6-astra": "Verdict two."}
MODELS = sorted(TEXT)


def _read_both(lab, items, run="r1", texts=TEXT):
    for model, fake in (("claude-opus-5-5", FakeAnthropic), ("gpt-6-astra", FakeOpenAI)):
        sub = dict(SUBMIT, photos=[_photo(n, description=texts[model]) for n in (1, 2, 3)])
        sub["listing"] = dict(SUBMIT["listing"], verdict=VERDICT[model])
        turn = ([("submit_reading", sub)], "tool_use" if fake is FakeAnthropic else "completed")
        dr.read_listing(lab, items, "t", 7, model, run=run, budget=dr.Budget(50), client=fake([turn]), log=_quiet)


def _no_names(html):
    return not any(m in html for m in MODELS)


def test_the_lab_page_shows_both_readings_blind_and_takes_a_vote(repo, tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from nest.web.app import app

    lab, items = _lab(tmp_path)
    monkeypatch.setenv(ll.ENV, str(lab))
    _read_both(lab, items)
    pair, recs, ids = dr.current_pair(lab, "t:100")
    with TestClient(app) as c:
        page = c.get("/develop/photo-lab/item", params={"key": "t:100"}).text
        assert 'id="blind"' in page and "Text one." in page and "Text two." in page
        assert page.index(TEXT[pair["A"]]) < page.index(TEXT[pair["B"]])
        assert "Verdict one." in page and "Listing reader X" in page
        assert _no_names(page)                                               # no model name anywhere
        assert 'name="a_id" value="%s"' % ids["A"] in page
        r = c.post("/develop/photo-lab/vote", data={"key": "t:100", "choice": "A", "vote_note": "saw more",
                                                    "a_id": ids["A"], "b_id": ids["B"]}, follow_redirects=False)
        assert r.status_code == 303 and "voted=t%3A100" in r.headers["location"]
        bad = c.post("/develop/photo-lab/vote", data={"key": "t:100", "choice": "maybe", "vote_note": "typed reason",
                                                      "a_id": ids["A"], "b_id": ids["B"]})
        # refused: the typed reason comes back inside the comparison; the label form is not marked changed
        assert bad.status_code == 422 and "typed reason" in bad.text
        assert "\n  dirty = true;\n" not in bad.text                 # the label form's own after-error flag
        agree = c.get("/develop/photo-lab/agreement").text
        assert "Reveal the models" in agree
        assert "<th>Model</th>" not in agree                                # no per-model result before the reveal
        c.post("/develop/photo-lab/reveal", follow_redirects=False)
        agree = c.get("/develop/photo-lab/agreement").text
        assert "<td>%s</td><td>1</td><td>0</td>" % pair["A"] in agree
        page = c.get("/develop/photo-lab/item", params={"key": "t:100"}).text
        assert "&middot; <span class=\"muted\">%s</span>" % pair["A"] in page and "saw more" in page
        assert "recorded as sighted" in page
    assert dr.latest_votes(lab)["t:100"]["a"] == pair["A"] and dr.latest_votes(lab)["t:100"]["blind"] is True


def test_a_vote_on_readings_that_changed_is_refused_and_an_old_vote_is_not_counted(repo, tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from nest.web.app import app

    lab, items = _lab(tmp_path)
    monkeypatch.setenv(ll.ENV, str(lab))
    _read_both(lab, items)
    pair, recs, ids = dr.current_pair(lab, "t:100")
    dr.save_vote(lab, "t:100", "A", "", pair, ids, blind=True)
    assert dr.tally(lab)["n"] == 1
    _read_both(lab, items, run="r2", texts={"claude-opus-5-5": "New one.", "gpt-6-astra": "New two."})
    t = dr.tally(lab)
    assert t["n"] == 0 and t["stale"] == 1                                  # the old vote judged other readings
    with TestClient(app) as c:
        page = c.get("/develop/photo-lab/item", params={"key": "t:100"}).text
        assert "You voted on an earlier reading" in page and "New one." in page
        r = c.post("/develop/photo-lab/vote", data={"key": "t:100", "choice": "B", "vote_note": "kept",
                                                    "a_id": ids["A"], "b_id": ids["B"]})   # the page was older
        assert r.status_code == 409 and "kept" in r.text
    assert dr.tally(lab)["n"] == 0


def test_a_vote_after_the_reveal_is_sighted_and_a_later_reading_is_blind_again(tmp_path):
    lab, items = _lab(tmp_path)
    _read_both(lab, items)
    pair, recs, ids = dr.current_pair(lab, "t:100")
    dr.save_vote(lab, "t:100", "A", "", pair, ids, blind=True)
    dr.reveal(lab)
    assert dr.is_revealed(lab, recs.values())
    dr.save_vote(lab, "t:100", "B", "", pair, ids, blind=not dr.is_revealed(lab, recs.values()))
    t = dr.tally(lab)
    assert t["n"] == 1 and t["sighted"] == 0 and t["models"][pair["A"]]["won"] == 1   # the blind vote stands
    _read_both(lab, items, run="r2")
    _p, recs2, _i = dr.current_pair(lab, "t:100")
    assert not dr.is_revealed(lab, recs2.values()) and dr.unrevealed_pairs(lab) == 3   # blind again


def test_a_photo_read_by_one_model_shows_no_blind_section(repo, tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from nest.web.app import app

    lab, items = _lab(tmp_path)
    monkeypatch.setenv(ll.ENV, str(lab))
    fake = FakeAnthropic([([("submit_reading", dict(SUBMIT, photos=[_photo(n) for n in (1, 2, 3)]))], "tool_use")])
    dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(50), client=fake, log=_quiet)
    with TestClient(app) as c:
        assert 'id="blind"' not in c.get("/develop/photo-lab/item", params={"key": "t:100"}).text
        assert c.post("/develop/photo-lab/vote", data={"key": "t:100", "choice": "A"}).status_code == 422


def test_a_submission_without_its_scores_is_sent_back_once(tmp_path):
    lab, items = _lab(tmp_path)
    bare = _photo(2)
    bare["scores"] = {"light": {"score": 4, "note": "n"}}
    first = dict(SUBMIT, photos=[_photo(1), bare, _photo(3)])
    fixed = dict(SUBMIT, photos=[_photo(1), _photo(2), _photo(3)])
    fake = FakeAnthropic([([("submit_reading", first)], "tool_use"), ([("submit_reading", fixed)], "tool_use")])
    out = dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(50), client=fake,
                          log=_quiet)
    assert out["status"] == "ok" and out["incomplete"] == [] and out["rounds"] == 2
    back = fake.requests[1]["messages"][-1]["content"][0]
    assert back["is_error"] is True and "PHOTO 2 has no score for finish" in back["content"][0]["text"]
    assert dr.latest_readings(lab)["t:101"]["claude-opus-5-5"]["label"]["judgments"]["scores"]["finish"]["score"] is None
    assert dr.incomplete(fixed, 3) == [] and dr.incomplete({"photos": []}, 1) == [
        "PHOTO 1 is missing", "the listing part is missing"]


def test_a_listing_the_human_labeled_is_read_without_the_worked_readings(tmp_path):
    human = {"t:100": {"photo_class": "unit_room", "rooms": ["studio_main"], "answers": {}, "description": "W",
                       "touched": ["description"]}}
    lab, items = _lab(tmp_path, human=human)
    assert "## 5." in dr.handbook_text() and "## 5." not in dr.handbook_text(worked=False)
    assert "## 4." in dr.handbook_text(worked=False)
    assert dr.human_labeled(lab, items, "t", 7) and not dr.human_labeled(lab, items, "t", 8)
    seen = []
    for lid in (7, 8):
        photos = [_photo(n) for n in range(1, len(dr.listing_items(items, "t", lid)) + 1)]
        fake = FakeAnthropic([([("submit_reading", dict(SUBMIT, photos=photos))], "tool_use")])
        dr.read_listing(lab, items, "t", lid, "claude-opus-5-5", run="r1", budget=dr.Budget(50), client=fake,
                        log=_quiet)
        seen.append(fake.requests[0]["system"][0]["text"])
    assert "## 5." not in seen[0] and "## 5." in seen[1]


# --- review fixes: the loop and the cap --------------------------------------------------------------------------
def test_the_cap_counts_across_listings_and_a_listing_starts_only_with_room_for_two_turns(tmp_path):
    lab, items = _lab(tmp_path)
    one = ([("submit_reading", dict(SUBMIT, photos=[_photo(n) for n in (1, 2, 3)]))], "tool_use")
    fake = FakeAnthropic([one])
    budget = dr.Budget(50)
    dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=budget, client=fake, log=_quiet)
    logged = sum(c["cost_usd"] for c in dr._lines(lab, dr.CALLS_FILE) if c["event"] == "done")
    assert budget.spent == pytest.approx(logged)
    first = [c for c in dr._lines(lab, dr.CALLS_FILE) if c["event"] == "send"][0]["worst_usd"]
    # listing 8 needs room for two turns: a cap below spent + 2 x its first worst case refuses it before sending
    budget.cap = budget.spent + first * 1.5
    fake8 = FakeAnthropic([one])
    with pytest.raises(dr.SpendCapReached):
        dr.read_listing(lab, items, "t", 8, "claude-opus-5-5", run="r1", budget=budget, client=fake8, log=_quiet)
    assert fake8.requests == []


def test_the_next_worst_case_counts_the_previous_output(tmp_path):
    lab, items = _lab(tmp_path)
    half = dict(SUBMIT, photos=[_photo(1), _photo(2)])
    big = {"output_tokens": 30000, "input_tokens": 50000, "cache_creation_input_tokens": 0}
    fake = FakeAnthropic([([("submit_reading", half)], "tool_use", big),
                          ([("submit_reading", dict(SUBMIT, photos=[_photo(n) for n in (1, 2, 3)]))], "tool_use")])
    dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(50), client=fake, log=_quiet)
    sends = [c for c in dr._lines(lab, dr.CALLS_FILE) if c["event"] == "send"]
    # the send-back round resends the 30k-token submission: its worst case covers that input
    assert sends[1]["worst_usd"] >= dr.worst_case("claude-opus-5-5", 80000, dr.max_out("claude-opus-5-5", 3))


def test_a_held_submission_is_kept_whatever_ends_the_conversation(tmp_path):
    lab, items = _lab(tmp_path)
    half = ([("submit_reading", dict(SUBMIT, photos=[_photo(1), _photo(2)]))], "tool_use")
    for i, ending in enumerate([[Timeout("lost")], [([], "end_turn"), ([], "end_turn")],
                                [([("submit_reading", {"photos": []})], "tool_use")]]):
        run = "r%d" % i
        out = dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run=run, budget=dr.Budget(50),
                              client=FakeAnthropic([half] + ending), log=_quiet)
        assert out["status"] == "kept_incomplete" and out["missing"] == ["t:102"], (i, out)
        line = [r for r in dr._lines(lab, dr.LISTINGS_FILE) if r["run"] == run][-1]
        assert line["status"] == "kept_incomplete" and len(line["submission"]["photos"]) == 2   # the better one


def test_a_held_submission_is_saved_before_the_cap_stops_the_run(tmp_path):
    lab, items = _lab(tmp_path)
    half = ([("submit_reading", dict(SUBMIT, photos=[_photo(1), _photo(2)]))], "tool_use")
    budget = dr.Budget(50)
    fake = FakeAnthropic([half])
    real_check = budget.check
    calls = []

    def check(worst):
        calls.append(worst)
        if len(calls) > 1:                      # the send-back round would pass the cap
            raise dr.SpendCapReached("cap")
        real_check(worst)

    budget.check = check
    with pytest.raises(dr.SpendCapReached):
        dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=budget, client=fake, log=_quiet)
    assert set(dr.latest_readings(lab)) == {"t:100", "t:101"}
    assert dr.latest_reader_listings(lab)[("t", 7)]["claude-opus-5-5"]["status"] == "kept_incomplete"


def test_a_cut_off_submission_is_sent_back_as_cut_off(tmp_path):
    lab, items = _lab(tmp_path)
    cut = ([("submit_reading", dict(SUBMIT, photos=[_photo(n) for n in (1, 2, 3)]))], "max_tokens")
    whole = ([("submit_reading", dict(SUBMIT, photos=[_photo(n) for n in (1, 2, 3)]))], "tool_use")
    fake = FakeAnthropic([cut, whole])
    out = dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(50), client=fake,
                          log=_quiet)
    assert out["status"] == "ok"
    back = fake.requests[1]["messages"][-1]["content"][0]["content"][0]["text"]
    assert "cut off at the output limit" in back


def test_a_duplicated_photo_is_checked_on_the_copy_that_is_saved(tmp_path):
    lab, items = _lab(tmp_path)
    bare = _photo(2)
    bare["scores"] = {}
    dup = dict(SUBMIT, photos=[_photo(1), bare, _photo(2), _photo(3)])
    assert "PHOTO 2 appears more than once" in dr.incomplete(dup, 3)
    assert "PHOTO 2 has no score for light, finish, layout, cleanliness, storage, privacy, photo_honesty" in \
        dr.incomplete(dup, 3)


def test_thinking_and_reasoning_are_carried_forward_unchanged(tmp_path):
    lab, items = _lab(tmp_path)
    zoom = ("zoom", {"photo": 1, "box": [0, 0, 500, 500], "why": "floor"})
    whole = ([("submit_reading", dict(SUBMIT, photos=[_photo(n) for n in (1, 2, 3)]))], "tool_use")
    fa = FakeAnthropic([([zoom], "tool_use"), whole])
    dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(50), client=fa, log=_quiet)
    assistant = fa.requests[1]["messages"][1]["content"]
    assert assistant[0] == {"type": "thinking", "thinking": "", "signature": "sig1"}
    fo = FakeOpenAI([([zoom], "completed"), ([("submit_reading", dict(SUBMIT, photos=[_photo(n) for n in (1, 2, 3)]))],
                                            "completed")])
    dr.read_listing(lab, items, "t", 7, "gpt-6-astra", run="r1", budget=dr.Budget(50), client=fo, log=_quiet)
    assert fo.requests[0]["include"] == ["reasoning.encrypted_content"] and fo.requests[0]["store"] is False
    carried = [i for i in fo.requests[1]["input"] if i.get("type") == "reasoning"]
    assert carried and carried[0]["encrypted_content"] == "enc1"


def test_a_one_number_area_is_read_as_a_point_not_a_crash(tmp_path):
    lab, items = _lab(tmp_path)
    sub = dict(SUBMIT, photos=[_photo(1, area_m2=[12]), _photo(2), _photo(3)])
    sub["listing"] = dict(SUBMIT["listing"], total_area_m2=[40])
    fake = FakeAnthropic([([("submit_reading", sub)], "tool_use")])
    out = dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(50), client=fake,
                          log=_quiet)
    assert out["status"] == "ok"
    assert dr.latest_readings(lab)["t:100"]["claude-opus-5-5"]["label"]["judgments"]["area_m2"] == [12.0, 12.0]


def test_a_resumed_run_starts_from_what_it_already_cost(tmp_path, monkeypatch, capsys):
    import importlib.util

    lab, items = _lab(tmp_path)
    spec = importlib.util.spec_from_file_location("g20_label_lab", str(
        __import__("pathlib").Path(__file__).resolve().parents[1] / "scripts" / "g20_label_lab.py"))
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    whole = ([("submit_reading", dict(SUBMIT, photos=[_photo(n) for n in (1, 2, 3)]))], "tool_use")
    fakes = []

    def fake_reader(model, client=None):
        f = FakeAnthropic([whole])
        fakes.append(f)
        return dr.AnthropicReader(model, f)

    monkeypatch.setattr(dr, "make_reader", fake_reader)
    args = ["read-deep", "--out", str(lab), "--listing", "t:7", "--models", "claude-opus-5-5", "--cap", "5",
            "--run", "R", "--confirm"]
    script.main(args)
    first = dr.run_spent(lab, "R")
    assert first > 0 and len(fakes) == 1
    script.main(args)                                   # resumed: listing 7 is done in R, nothing is sent
    assert len(fakes) == 1 and "already cost up to $%.3f" % first in capsys.readouterr().out


def test_an_example_shows_only_what_the_human_set_and_judged_labels_come_first(tmp_path):
    human = {
        "t:200": {"photo_class": "unit_room", "rooms": ["kitchen"], "description": "words",
                  "touched": ["description", "q_dishwasher"],
                  "answers": {"dishwasher": "absent", "room_in_full": "most_of_room"},
                  "judgments": {"scores": {"light": {"score": 4, "note": "pre-filled"}}}},
        "t:201": {"photo_class": "unit_room", "rooms": ["bathroom"], "description": "judged",
                  "touched": ["description", "j_light", "area"], "answers": {},
                  "judgments": {"scores": {"light": {"score": 2, "note": "one small window"}},
                                "area_m2": [3.5, 4.0]}}}
    lab, items = _lab(tmp_path, human=human)
    ex = dr.human_examples(lab, items, ("t", 7))
    assert [i["key"] for i, _ in ex] == ["t:201", "t:200"]                 # the label with judgments first
    shown = dr.example_shown(human["t:200"])
    assert shown["set by the Human"] == {"answers": {"dishwasher": "absent"}}  # room_in_full was the pre-fill
    kept = shown["kept as pre-filled by an earlier reader (the Human did not change it)"]
    assert kept == {"photo_class": "unit_room", "rooms": ["kitchen"]}
    assert "scores" not in shown["set by the Human"]                       # an untouched (pre-filled) score
    judged = dr.example_shown(human["t:201"])["set by the Human"]
    assert judged["scores"] == {"light": {"score": 2, "note": "one small window"}} and judged["area_m2"] == [3.5, 4.0]
