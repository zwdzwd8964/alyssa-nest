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
            h = dict({"notes": {}, "touched": [], "answers": {}, "rooms": [], "note": ""}, **h)   # as the form saves
            fh.write(json.dumps({"key": key, "human": h, "saved_at": "2026-10-21T05:%02d:00Z" % i}) + "\n")
    return lab, ll.load_items(lab)


def _ok_photo(n, **kw):
    """A photo reading that passes every check (unlike _photo, whose finish score is deliberately off the scale)."""
    p = _photo(n, scores={d: {"score": 3, "note": "n"} for d in ll.SCORE_DIMS}, answers=[])
    p.update(kw)
    return p


def _photo(n, **kw):
    p = {"photo": n, "photo_class": "unit_room", "rooms": ["studio_main"],
         "answers": [{"question": "room_in_full", "value": "most_of_room", "cue": "four walls"},
                     {"question": "natural_light", "value": "bright", "cue": "two large windows"},
                     {"question": "street", "value": "busy_avenue", "cue": "not asked for a room"}],
         "scores": dict({d: {"score": 3, "note": "n"} for d in ll.SCORE_DIMS},
                        light={"score": 4, "note": "two windows"}, finish={"score": 9, "note": "?"},
                        layout={"score": 0, "note": "cannot tell"}),
         "era": "prewar", "era_cue": "radiator", "area_m2": [25, 30], "area_seen_m2": [20, 25],
         "area_basis": "a full bed",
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
        if isinstance(turn, BaseException):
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
        if isinstance(turn, BaseException):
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
    assert [c["event"] for c in calls] == ["send", "done", "send", "done", "submission"]
    assert calls[-1]["submission"]["photos"][0]["photo"] == 1               # the raw words, logged on arrival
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
        dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(0.10), client=fake,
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
    for model, fake, stop in (("claude-opus-5-5", FakeAnthropic, "tool_use"), ("gpt-6-astra", FakeOpenAI, "completed")):
        dr.read_listing(lab, items, "t", 7, model, run="r1", budget=dr.Budget(50),
                        client=fake([([("submit_reading", sub)], stop)]), log=_quiet)
    assert [k for k in dr.truth_agreement(lab) if k not in ("hidden", "not_compared", "over_prefill")] == []      # hidden until the reveal
    dr.reveal(lab)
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
    assert [k for k in dr.truth_agreement(lab) if k not in ("hidden", "not_compared", "over_prefill")] == []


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
def test_the_cap_counts_across_listings_and_a_listing_that_can_afford_one_call_submits_at_once(tmp_path):
    lab, items = _lab(tmp_path)
    one = ([("submit_reading", dict(SUBMIT, photos=[_photo(n) for n in (1, 2, 3)]))], "tool_use")
    budget = dr.Budget(50)
    dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=budget, client=FakeAnthropic([one]),
                    log=_quiet)
    logged = sum(c["cost_usd"] for c in dr._lines(lab, dr.CALLS_FILE) if c["event"] == "done")
    assert budget.spent == pytest.approx(logged)
    # GPT: room for one call but not for a zoom round and a submission after it: the call is forced to submit
    two = ([("submit_reading", dict(SUBMIT, photos=[_photo(1), _photo(2)]))], "completed")
    probe = FakeOpenAI([two])
    dr.read_listing(lab, items, "t", 8, "gpt-6-astra", run="probe", budget=dr.Budget(50), client=probe, log=_quiet)
    first = [c for c in dr._lines(lab, dr.CALLS_FILE) if c["event"] == "send" and c["run"] == "probe"][0]["worst_usd"]
    budget.cap = budget.spent + first * 1.2
    fake8 = FakeOpenAI([two])
    out = dr.read_listing(lab, items, "t", 8, "gpt-6-astra", run="r1", budget=budget, client=fake8, log=_quiet)
    assert out["status"] == "ok" and fake8.requests[0]["tool_choice"] == {"type": "function", "name": "submit_reading"}
    # Claude cannot be forced: with room for one call only it does not start
    claude_first = [c for c in dr._lines(lab, dr.CALLS_FILE) if c["event"] == "send" and c["run"] == "r1"
                    and c["reader"] == "claude-opus-5-5"][0]["worst_usd"]
    budget.cap = budget.spent + claude_first * 1.2
    fake9 = FakeAnthropic([one])
    with pytest.raises(dr.SpendCapReached):
        dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r2", budget=budget, client=fake9, log=_quiet)
    assert fake9.requests == []


def test_a_forced_claude_round_is_told_not_to_zoom_when_two_calls_fit(tmp_path, monkeypatch):
    lab, items = _lab(tmp_path)
    monkeypatch.setattr(dr, "CROPS_PER_ROUND", 200)          # a zoom round's next input looks huge: force at once
    one = ([("submit_reading", dict(SUBMIT, photos=[_photo(n) for n in (1, 2, 3)]))], "tool_use")
    fake = FakeAnthropic([one])
    out = dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(2.0), client=fake,
                          log=_quiet)
    assert out["status"] == "ok"
    told = fake.requests[0]["messages"][0]["content"][-1]
    assert told["type"] == "text" and "Do not zoom" in told["text"]


def test_the_look_ahead_also_guards_later_zoom_rounds(tmp_path):
    lab, items = _lab(tmp_path)
    zoom = ("zoom", {"photo": 1, "box": [0, 0, 500, 500], "why": "floor"})
    whole = ([("submit_reading", dict(SUBMIT, photos=[_photo(n) for n in (1, 2, 3)]))], "completed")
    budget = dr.Budget(50)
    real_cost = dr.cost

    def cost_then_tighten(model, usage, *a):
        c = real_cost(model, usage, *a)
        if not getattr(cost_then_tighten, "done", False):
            cost_then_tighten.done = True
            budget.cap = budget.spent + c + 1.5        # after round 0: room for one more call, not two
        return c

    import nest.vision.deep_reader as mod
    orig = mod.cost
    mod.cost = cost_then_tighten
    try:
        fake = FakeOpenAI([([zoom], "completed"), whole])
        out = dr.read_listing(lab, items, "t", 7, "gpt-6-astra", run="r1", budget=budget, client=fake, log=_quiet)
    finally:
        mod.cost = orig
    sends = [c for c in dr._lines(lab, dr.CALLS_FILE) if c["event"] == "send"]
    assert out["status"] == "ok" and sends[1]["final"] is True
    assert fake.requests[1]["tool_choice"] == {"type": "function", "name": "submit_reading"}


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
                  "judgments": {"scores": {"light": {"score": 4, "note": ""}}, "era": {"value": "prewar", "cue": ""},
                                "area_m2": [5, 7], "evidence": "direct", "flags": ["wide_angle"]},
                  "verdict": "pre-filled verdict", "panels": [{"name": "left"}]},
        "t:201": {"photo_class": "unit_room", "rooms": ["bathroom"], "description": "judged",
                  "touched": ["description", "j_light", "area"], "answers": {},
                  "judgments": {"scores": {"light": {"score": 2, "note": "one small window"}},
                                "area_m2": [3.5, 4.0], "area_basis": "the tub is 1.5 m"}},
        "t:100": {"photo_class": "unit_room", "rooms": ["kitchen"], "description": "newer judged",
                  "touched": ["description", "era"], "answers": {},
                  "judgments": {"era": {"value": "postwar", "cue": "pink tile"}}}}
    lab, items = _lab(tmp_path, human=human)
    ex = dr.human_examples(lab, items, ("t", 99))
    assert [i["key"] for i, _ in ex] == ["t:100", "t:201", "t:200"]       # judged first, the newest first
    shown = dr.example_shown(human["t:200"])
    assert shown["set by the Human"] == {"answers": {"dishwasher": "absent"}}  # room_in_full was the pre-fill
    kept = shown["kept as pre-filled by an earlier reader (the Human did not change it)"]
    assert kept == {"photo_class": "unit_room", "rooms": ["kitchen"]}
    for untouched in ("scores", "era", "area_m2", "evidence", "flags", "panels"):
        assert untouched not in shown["set by the Human"], untouched      # pre-selected values are not theirs
    assert "the Human's verdict" not in shown
    judged = dr.example_shown(human["t:201"])["set by the Human"]
    assert judged["scores"] == {"light": {"score": 2, "note": "one small window"}} and judged["area_m2"] == [3.5, 4.0]
    # what the Human typed beside a judgment is theirs, whether or not they changed the value
    assert judged["notes on judgments"] == {"score notes": {"light": "one small window"}, "area basis": "the tub is 1.5 m"}
    assert dr.example_shown(human["t:100"])["set by the Human"]["notes on judgments"] == {"era cue": "pink tile"}



# --- review round 2 ----------------------------------------------------------------------------------------------
def _script():
    import importlib.util

    path = __import__("pathlib").Path(__file__).resolve().parents[1] / "scripts" / "g20_label_lab.py"
    spec = importlib.util.spec_from_file_location("g20_label_lab_t", str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _pack(tmp_path, lab, *only):
    work = tmp_path / "work"
    args = ["cc-pack", "--out", str(lab), "--work", str(work)]
    for o in only:
        args += ["--only", o]
    _script().main(args)
    return work, json.loads((work / "manifest.json").read_text(encoding="utf-8"))


def _write(path, sub):
    __import__("pathlib").Path(path).write_text(json.dumps(sub), encoding="utf-8")


def test_cc_import_saves_only_a_clean_reading_by_the_packs_photo_order(tmp_path, capsys):
    lab, items = _lab(tmp_path)
    work, manifest = _pack(tmp_path, lab, "t:7", "t:8")
    m7, m8 = [m for m in manifest if m["key"] == "t:7"][0], [m for m in manifest if m["key"] == "t:8"][0]
    assert m7["media_ids"] == [100, 101, 102]
    ok = dict(SUBMIT, photos=[_ok_photo(n, description="photo %d" % n) for n in (1, 2, 3)])
    _write(m7["out"], ok)
    bad = dict(SUBMIT, photos=[_ok_photo(1)])                             # PHOTO 2 missing: never imported
    _write(m8["out"], bad)
    _script().main(["cc-import", "--out", str(lab), "--work", str(work), "--run", "cc1"])
    got = ll.latest_claude(lab)
    assert set(got) == {"t:100", "t:101", "t:102"}
    assert got["t:101"]["label"]["description"] == "photo 2"               # PHOTO 2 is m101, as the pack showed
    assert "not imported" in capsys.readouterr().out
    subs = dr._lines(lab, "claude_submissions.jsonl")
    assert {(r["key"], r["imported"]) for r in subs} == {("t:7", True), ("t:8", False)}   # the raw words kept
    # the lab changes after the pack: a photo the pack showed is gone; the import refuses that listing
    rows = [json.loads(x) for x in (lab / "items_t.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    for r in rows:
        if r["media_id"] == 101:
            r["image"]["local"] = None
    (lab / "items_t.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    _script().main(["cc-import", "--out", str(lab), "--work", str(work), "--run", "cc2"])
    assert "the lab changed since the pack" in capsys.readouterr().out
    assert all(r["run"] == "cc1" for r in ll.latest_claude(lab).values())


def test_cc_import_with_accept_incomplete_keeps_the_earlier_prefill_of_an_unfinished_photo(tmp_path):
    lab, items = _lab(tmp_path)
    work, manifest = _pack(tmp_path, lab, "t:7")
    m7 = manifest[0]
    _write(m7["out"], dict(SUBMIT, photos=[_ok_photo(n, description="first %d" % n) for n in (1, 2, 3)]))
    _script().main(["cc-import", "--out", str(lab), "--work", str(work), "--run", "cc1"])
    stub = {"photo": 2}
    partial = {"photos": [_ok_photo(1, description="second 1"), stub, _ok_photo(2, description="dup")]}
    _write(m7["out"], partial)                                             # no listing part, PHOTO 3 missing
    _script().main(["cc-import", "--out", str(lab), "--work", str(work), "--run", "cc2", "--accept-incomplete"])
    got = ll.latest_claude(lab)
    assert got["t:100"]["label"]["description"] == "second 1" and got["t:100"]["label"]["status"] == "kept_incomplete"
    assert got["t:101"]["label"]["description"] == "first 2"               # the stub (first copy) was not finished
    assert got["t:102"]["run"] == "cc1"
    assert ll.latest_claude_listings(lab)[("t", 7)]["run"] == "cc1"        # no listing part: the earlier one stays


def test_check_submission_reports_what_the_cleaning_would_drop_and_never_raises(tmp_path):
    good = _ok_photo(1, answers=[{"question": "room_in_full", "value": "most_of_room", "cue": "c"}])
    assert dr.check_submission(dict(SUBMIT, photos=[good]), 1) == []
    cases = {
        "rooms": _ok_photo(1, rooms=["hallway"]),                         # a common-area room in a unit photo
        "no rooms": _ok_photo(1, rooms=[]),
        "not asked": _ok_photo(1, answers=[{"question": "street", "value": "busy_avenue", "cue": "c"}]),
        "not an answer": _ok_photo(1, answers=[{"question": "room_in_full", "value": "present", "cue": "c"}]),
        "panel room": _ok_photo(1, panels=[{"name": "left", "photo_class": "unit_room", "rooms": ["lobby"],
                                            "area_m2": [], "description": "d", "description_zh": "z"}]),
        "panels object": _ok_photo(1, panels={"name": "left"}),
        "rooms number": _ok_photo(1, rooms=1),
        "flags number": _ok_photo(1, flags=1),
    }
    for name, photo in cases.items():
        assert dr.check_submission(dict(SUBMIT, photos=[photo]), 1), name
    assert "photo number 2.0 is not one of 1-1" in dr.check_submission(dict(SUBMIT, photos=[_ok_photo(2.0)]), 1)
    assert dr.check_submission(dict(SUBMIT, photos=3), 1)                 # a malformed submission: reported
    assert dr.check_submission([1, 2], 1) == ["the submission is not an object"]


def test_an_unknown_listing_era_stays_unknown_and_its_cue_is_kept(tmp_path):
    summary = dr.to_summary(dict(SUBMIT["listing"], building_era="unknown",
                                 era_cue="No facade; the radiators could be prewar or postwar."))
    saved = ll.clean_listing_summary(summary)
    assert saved["building_era"] == "unknown" and "radiators" in saved["era_text"]
    assert ll.clean_listing_summary({"building_era": "unknown. but prewar radiators"})["building_era"] == "unknown"
    assert ll.clean_listing_summary({"building_era": "prewar. Cues: brick"})["building_era"] == "prewar"


def test_the_prefill_shows_its_own_cue_never_the_earlier_readers(tmp_path):
    item = {"ai": {"answers": {"dishwasher": {"answer": "present", "cue": "the earlier reader's words"}}}}
    rec = {"label": {"photo_class": "unit_room", "rooms": ["kitchen"], "answers": {"dishwasher": "present"},
                     "cues": {"dishwasher": "panel left of the sink"}}}
    assert ll.shown_label(item, rec)["answers"]["dishwasher"]["cue"] == "panel left of the sink"
    rec["label"].pop("cues")
    assert ll.shown_label(item, rec)["answers"]["dishwasher"]["cue"] == ""


def test_a_listing_the_human_labeled_gets_no_phrase_from_their_labels(tmp_path):
    text = dr.handbook_text(worked=False)
    for phrase in ("squeezed into two parts", "two rooms in one collage", "brick outside", "no oven visible",
                   "cannot tell whether there is another room", "a small single kitchen"):
        assert phrase not in text, phrase
    assert "Dare to judge" in text and "## 3." in text


def test_a_resent_call_keeps_the_first_ones_worst_case_and_calls_pair_by_uid(tmp_path):
    lab, items = _lab(tmp_path)
    base = {"run": "R", "reader": "claude-opus-5-5", "batch": "t", "listing_id": 7, "round": 0}
    dr._append(lab, dr.CALLS_FILE, dict(base, event="send", worst_usd=0.4))               # killed, no line after
    dr._append(lab, dr.CALLS_FILE, dict(base, event="send", uid="u1", worst_usd=0.4))     # the resumed run
    dr._append(lab, dr.CALLS_FILE, dict(base, event="done", uid="u1", cost_usd=0.1))
    assert dr.spend(lab)["R"]["claude-opus-5-5"] == {"known": 0.1, "unknown_max": 0.4}
    assert dr.run_spent(lab, "R") == 0.5


def test_a_stopped_run_saves_the_held_reading_and_logs_the_call_in_flight(tmp_path):
    lab, items = _lab(tmp_path)
    half = ([("submit_reading", dict(SUBMIT, photos=[_photo(1), _photo(2)]))], "tool_use")
    budget = dr.Budget(50)
    with pytest.raises(KeyboardInterrupt):
        dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=budget,
                        client=FakeAnthropic([half, KeyboardInterrupt()]), log=_quiet)
    line = dr.latest_reader_listings(lab)[("t", 7)]["claude-opus-5-5"]
    assert line["status"] == "kept_incomplete" and set(dr.latest_readings(lab)) == {"t:100", "t:101"}
    calls = dr._lines(lab, dr.CALLS_FILE)
    assert calls[-1]["event"] == "interrupted" and calls[-1]["cost_usd_max"] > 0
    assert dr.spend(lab)["r1"]["claude-opus-5-5"]["unknown_max"] == pytest.approx(calls[-1]["cost_usd_max"], abs=1e-4)


def test_an_unfinished_photo_is_not_saved_as_a_reading(tmp_path):
    lab, items = _lab(tmp_path)
    cut = ([("submit_reading", dict(SUBMIT, photos=[_photo(1), _photo(2), {"photo": 3}]))], "max_tokens")
    out = dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(50),
                          client=FakeAnthropic([cut, Timeout("lost")]), log=_quiet)
    assert out["status"] == "kept_incomplete" and out["missing"] == ["t:102"]
    assert set(dr.latest_readings(lab)) == {"t:100", "t:101"}


def test_a_missing_key_sends_nothing_and_a_refused_connection_costs_nothing(tmp_path, monkeypatch):
    lab, items = _lab(tmp_path)
    monkeypatch.setattr("nest.config.get_secret", lambda *a, **k: None)
    with pytest.raises(RuntimeError):
        dr.read_listing(lab, items, "t", 7, "gpt-6-astra", run="r1", budget=dr.Budget(50), log=_quiet)
    assert dr._lines(lab, dr.CALLS_FILE) == []

    class ConnectError(Exception):
        pass

    class APIConnectionError(Exception):
        pass

    e = APIConnectionError("connection refused")
    e.__cause__ = ConnectError("refused")
    budget = dr.Budget(50)
    dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r2", budget=budget, client=FakeAnthropic([e]),
                    log=_quiet)
    assert budget.spent == 0.0


def test_an_incomplete_side_is_marked_and_left_out_of_the_votes_and_the_agreement(repo, tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from nest.web.app import app

    human = {"t:100": {"photo_class": "unit_room", "rooms": ["studio_main"], "description": "x", "touched": ["class"],
                       "answers": {}}}
    lab, items = _lab(tmp_path, human=human)
    monkeypatch.setenv(ll.ENV, str(lab))
    _read_both(lab, items)
    half = ([("submit_reading", dict(SUBMIT, photos=[_photo(1), _photo(2)]))], "tool_use")
    dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r2", budget=dr.Budget(50),
                    client=FakeAnthropic([half, Timeout("lost")]), log=_quiet)
    pair, recs, ids = dr.current_pair(lab, "t:100")
    dr.save_vote(lab, "t:100", "A", "", pair, ids, blind=True)
    assert dr.tally(lab)["incomplete"] == 1 and dr.tally(lab)["n"] == 0
    dr.reveal(lab)
    assert "claude-opus-5-5" not in dr.truth_agreement(lab)                # its reading of t:100 did not finish
    with TestClient(app) as c:
        assert "did not finish every photo" in c.get("/develop/photo-lab/item", params={"key": "t:100"}).text


def test_a_pair_seen_named_stays_named_and_a_new_pair_is_shuffled_anew(tmp_path):
    lab, items = _lab(tmp_path)
    _read_both(lab, items)
    dr.reveal(lab)
    one = ([("submit_reading", dict(SUBMIT, photos=[_photo(n) for n in (1, 2, 3)]))], "tool_use")
    dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r2", budget=dr.Budget(50),
                    client=FakeAnthropic([one]), log=_quiet)
    _p, recs, _i = dr.current_pair(lab, "t:100")
    assert dr.is_revealed(lab, recs.values())       # the other side was shown named: no longer blind (r2 C17)
    _read_both(lab, items, run="r3")
    _p, recs, _i = dr.current_pair(lab, "t:100")
    assert not dr.is_revealed(lab, recs.values())
    epochs = [dr.View(lab).pair("t:%d" % k)[0] for k in (100, 101, 102)]
    assert all(e is not None for e in epochs)


def test_reading_ids_name_neither_model_nor_run(tmp_path):
    lab, items = _lab(tmp_path)
    _read_both(lab, items)
    _p, _r, ids = dr.current_pair(lab, "t:100")
    for v in ids.values():
        assert len(v) == 16 and "r1" not in v and "claude" not in v and "gpt" not in v


def test_the_agreement_names_no_model_on_photos_still_hidden(tmp_path):
    human = {"t:100": {"photo_class": "unit_room", "rooms": ["studio_main"], "description": "x", "touched": ["class"],
                       "answers": {}}}
    lab, items = _lab(tmp_path, human=human)
    _read_both(lab, items)
    t = dr.truth_agreement(lab)
    assert t["hidden"] == 1 and set(t) == set(("hidden", "not_compared", "over_prefill"))
    dr.reveal(lab)
    t = dr.truth_agreement(lab)
    assert t["hidden"] == 0 and set(t) - set(("hidden", "not_compared", "over_prefill")) == set(MODELS)


def test_one_cutoff_per_photo_for_every_model(tmp_path):
    lab, items = _lab(tmp_path)
    _read_both(lab, items)
    with open(lab / ll.LABELS_FILE, "a", encoding="utf-8") as fh:              # labeled after seeing the pair
        fh.write(json.dumps({"key": "t:100", "saved_at": dr.stamp(), "human": {
            "photo_class": "unit_room", "rooms": ["studio_main"], "touched": ["class"], "answers": {},
            "description": "seen"}}) + "\n")
    one = ([("submit_reading", dict(SUBMIT, photos=[_photo(n) for n in (1, 2, 3)]))], "tool_use")
    dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r2", budget=dr.Budget(50),
                    client=FakeAnthropic([one]), log=_quiet)
    dr.reveal(lab)
    assert [k for k in dr.truth_agreement(lab) if k not in ("hidden", "not_compared", "over_prefill")] == []      # no model is scored on that label


def test_label_before_takes_the_newest_label_before_and_skips_unusable(tmp_path):
    hist = [{"key": "k", "saved_at": "2026-10-21T01:00:00Z", "human": {"photo_class": "street"}},
            {"key": "k", "saved_at": "2026-10-21T02:00:00Z", "human": {"photo_class": "exterior"}},
            {"key": "k", "saved_at": "2026-10-21T09:00:00Z", "human": {"photo_class": "unclear"}}]
    assert dr.label_before(hist, "k", "2026-10-21T05:00:00.000000Z")["human"]["photo_class"] == "exterior"
    human = {"t:100": {"photo_class": "unit_room", "rooms": ["studio_main"], "description": "x", "touched": ["class"],
                       "answers": {}, "unusable": True}}
    lab, items = _lab(tmp_path, human=human)
    _read_both(lab, items)
    dr.reveal(lab)
    assert [k for k in dr.truth_agreement(lab) if k not in ("hidden", "not_compared", "over_prefill")] == []


def test_a_draft_keeps_what_the_human_had_touched():
    draft = ll.draft_from_form({"touched": "class,description,bogus", "photo_class": "common_area"})
    assert draft["touched"] == ["class", "description"]


def test_a_stale_vote_comes_back_without_its_choice_and_a_lost_pair_still_says_so(repo, tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from nest.web.app import app

    lab, items = _lab(tmp_path)
    monkeypatch.setenv(ll.ENV, str(lab))
    _read_both(lab, items)
    with TestClient(app) as c:
        r = c.post("/develop/photo-lab/vote", data={"key": "t:100", "choice": "B", "vote_note": "MY REASON",
                                                    "a_id": "old", "b_id": "old"})
        assert r.status_code == 409 and "MY REASON" in r.text
        assert 'value="B" checked' not in r.text
        # a third reader: no pair any more; the refusal and the note still show
        third = dict(dr._lines(lab, dr.LABELS_FILE)[0], reader="third-model", labeled_at=dr.stamp())
        dr._append(lab, dr.LABELS_FILE, third)
        r = c.post("/develop/photo-lab/vote", data={"key": "t:100", "choice": "A", "vote_note": "STILL MINE"})
        assert r.status_code == 422 and "STILL MINE" in r.text and "not saved" in r.text


def test_the_page_names_no_model_beside_a_blind_pair_even_with_a_claude_prefill(repo, tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from nest.web.app import app

    lab, items = _lab(tmp_path)
    monkeypatch.setenv(ll.ENV, str(lab))
    item = [i for i in items if i["key"] == "t:100"][0]
    ll.save_claude_label(lab, item, dr.to_label(item, _photo(1)), "claude-opus-5-5", run="cc")
    ll.save_claude_listing(lab, "t", 7, dr.to_summary(SUBMIT["listing"]), "claude-opus-5-5", run="cc")
    _read_both(lab, items)
    with TestClient(app) as c:
        page = c.get("/develop/photo-lab/item", params={"key": "t:100"}).text
        assert _no_names(page) and "Claude" not in page
        dr.reveal(lab)
        page = c.get("/develop/photo-lab/item", params={"key": "t:100"}).text
        assert "claude-opus-5-5" in page



# --- review round 3 ------------------------------------------------------------------------------------------
def test_cc_import_keeps_the_packs_order_when_the_lab_reorders_its_photos(tmp_path):
    lab, items = _lab(tmp_path)
    work, manifest = _pack(tmp_path, lab, "t:7")
    m7 = manifest[0]
    _write(m7["out"], dict(SUBMIT, photos=[_ok_photo(n, description="photo %d" % n) for n in (1, 2, 3)]))
    rows = [json.loads(x) for x in (lab / "items_t.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    for r in rows:                                     # the same photos, a new position order: m102 first
        r["position"] = {100: 1, 101: 2, 102: 0}.get(r["media_id"], r["position"])
    (lab / "items_t.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    _script().main(["cc-import", "--out", str(lab), "--work", str(work), "--run", "cc1"])
    got = ll.latest_claude(lab)
    assert got["t:100"]["label"]["description"] == "photo 1" and got["t:102"]["label"]["description"] == "photo 3"
    # an older manifest without media ids: the order comes from the pack's own PHOTO lines
    man = json.loads((work / "manifest.json").read_text(encoding="utf-8"))
    for m in man:
        m.pop("media_ids", None)
    (work / "manifest.json").write_text(json.dumps(man), encoding="utf-8")
    _script().main(["cc-import", "--out", str(lab), "--work", str(work), "--run", "cc2"])
    got = ll.latest_claude(lab)
    assert got["t:100"]["run"] == "cc2" and got["t:100"]["label"]["description"] == "photo 1"


def test_a_repack_moves_the_old_reading_aside_and_a_stale_reading_is_refused(tmp_path, capsys):
    import os

    lab, items = _lab(tmp_path)
    work, manifest = _pack(tmp_path, lab, "t:7")
    _write(manifest[0]["out"], dict(SUBMIT, photos=[_ok_photo(n) for n in (1, 2, 3)]))
    work, manifest = _pack(tmp_path, lab, "t:7")       # packed again: the old reading is moved to old/
    assert not __import__("pathlib").Path(manifest[0]["out"]).exists() and list((work / "old").iterdir())
    _write(manifest[0]["out"], dict(SUBMIT, photos=[_ok_photo(n) for n in (1, 2, 3)]))
    past = manifest[0]["packed_at"] - 100              # a reading older than its pack
    os.utime(manifest[0]["out"], (past, past))
    _script().main(["cc-import", "--out", str(lab), "--work", str(work), "--run", "cc1"])
    assert "older than its pack" in capsys.readouterr().out and ll.latest_claude(lab) == {}


def test_a_listing_without_a_reading_is_named_and_the_next_one_is_imported(tmp_path, capsys):
    lab, items = _lab(tmp_path)
    work, manifest = _pack(tmp_path, lab, "t:7", "t:8")
    m8 = [m for m in manifest if m["key"] == "t:8"][0]
    _write(m8["out"], dict(SUBMIT, photos=[_ok_photo(n) for n in (1, 2)]))
    _script().main(["cc-import", "--out", str(lab), "--work", str(work), "--run", "cc1"])
    assert "t:7: no reading" in capsys.readouterr().out and set(ll.latest_claude(lab)) == {"t:200", "t:201"}


def test_accept_incomplete_skips_any_photo_with_a_problem_and_the_page_says_so(repo, tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from nest.web.app import app

    lab, items = _lab(tmp_path)
    monkeypatch.setenv(ll.ENV, str(lab))
    work, manifest = _pack(tmp_path, lab, "t:7")
    _write(manifest[0]["out"], dict(SUBMIT, photos=[_ok_photo(n, description="first %d" % n) for n in (1, 2, 3)]))
    _script().main(["cc-import", "--out", str(lab), "--work", str(work), "--run", "cc1"])
    work, manifest = _pack(tmp_path, lab, "t:7")
    _write(manifest[0]["out"], {"photos": [_ok_photo(1, description="second 1"), _ok_photo(2, rooms=[])]})
    _script().main(["cc-import", "--out", str(lab), "--work", str(work), "--run", "cc2", "--accept-incomplete"])
    got = ll.latest_claude(lab)
    assert got["t:100"]["label"]["description"] == "second 1"
    assert got["t:101"]["label"]["description"] == "first 2"         # rooms [] is a problem: the earlier one stays
    with TestClient(app) as c:
        page = c.get("/develop/photo-lab/item", params={"key": "t:100"}).text
    assert "did not finish: check it with care" in page


def test_long_bases_and_cues_are_kept_whole():
    long = "x" * 1800
    assert len(dr.to_summary(dict(SUBMIT["listing"], area_basis=long, era_cue=long))["area_basis"]) == 1800
    assert len(ll.clean_judgments({"area_basis": long})["area_basis"]) == 1800


def test_a_save_records_the_prefill_the_page_showed(repo, tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from nest.web.app import app

    lab, items = _lab(tmp_path)
    monkeypatch.setenv(ll.ENV, str(lab))
    item = [i for i in items if i["key"] == "t:100"][0]
    shown = ll.save_claude_label(lab, item, dr.to_label(item, _ok_photo(1, description="what the page showed")),
                                 "claude-opus-5-5", run="a")
    ll.save_claude_label(lab, item, dr.to_label(item, _ok_photo(1, description="written later")), "claude-opus-5-5",
                         run="b")
    with TestClient(app) as c:
        r = c.post("/develop/photo-lab/item", data={"key": "t:100", "base": "", "shown_at": shown["labeled_at"],
                                                   "photo_class": "unit_room", "room": "studio_main",
                                                   "description": "mine"}, follow_redirects=False)
    assert r.status_code == 303
    assert ll.latest_labels(lab)["t:100"]["shown"]["description"] == "what the page showed"


def test_a_reading_alone_at_the_reveal_is_blind_once_its_pair_forms(tmp_path):
    lab, items = _lab(tmp_path)
    _read_both(lab, items)
    one = ([("submit_reading", dict(SUBMIT, photos=[_photo(1), _photo(2)]))], "tool_use")
    dr.read_listing(lab, items, "t", 8, "claude-opus-5-5", run="r1", budget=dr.Budget(50),
                    client=FakeAnthropic([one]), log=_quiet)
    dr.reveal(lab)                                      # listing 8 has one reading: nothing of it was shown named
    two = ([("submit_reading", dict(SUBMIT, photos=[_photo(1), _photo(2)]))], "completed")
    dr.read_listing(lab, items, "t", 8, "gpt-6-astra", run="r1", budget=dr.Budget(50),
                    client=FakeOpenAI([two]), log=_quiet)
    _p, recs, _i = dr.current_pair(lab, "t:200")
    assert not dr.is_revealed(lab, recs.values()) and dr.unrevealed_pairs(lab) == 2
    _p, recs, _i = dr.current_pair(lab, "t:100")
    assert dr.is_revealed(lab, recs.values())          # listing 7 was a pair at the reveal


def test_a_pair_written_after_a_reveal_is_shuffled_anew(tmp_path):
    lab, items = _lab(tmp_path)
    keys = ["t:%d" % k for k in range(40)]
    assert any(dr.blind_pair(lab, k, MODELS, epoch=1) != dr.blind_pair(lab, k, MODELS, epoch=0) for k in keys)
    _read_both(lab, items)
    dr.reveal(lab)
    _read_both(lab, items, run="r3")
    v = dr.View(lab)
    for k in ("t:100", "t:101", "t:102"):
        assert v.pair(k)[0] == dr.blind_pair(lab, k, MODELS, epoch=1)


def test_labels_made_over_one_models_prefill_and_single_reader_photos_are_not_compared(tmp_path):
    lab, items = _lab(tmp_path)
    item = [i for i in items if i["key"] == "t:100"][0]
    rec = ll.save_claude_label(lab, item, dr.to_label(item, _ok_photo(1)), "claude-opus-5-5", run="cc")
    shown = ll.shown_label(item, rec)
    ll.save_label(lab, item, ll.parse_form(item, {"photo_class": "unit_room", "room": "studio_main",
                                                  "description": "over the pre-fill"}), shown=shown)
    for key in ("t:101", "t:200"):
        it = [i for i in items if i["key"] == key][0]
        ll.save_label(lab, it, ll.parse_form(it, {"photo_class": "unit_room", "room": "studio_main",
                                                  "description": "plain", "touched": "class"}))
    _read_both(lab, items)
    one = ([("submit_reading", dict(SUBMIT, photos=[_photo(1), _photo(2)]))], "tool_use")
    dr.read_listing(lab, items, "t", 8, "claude-opus-5-5", run="r1", budget=dr.Budget(50),
                    client=FakeAnthropic([one]), log=_quiet)
    dr.reveal(lab)
    t = dr.truth_agreement(lab)
    assert t["over_prefill"] == 1 and t["not_compared"] == 1
    assert t["claude-opus-5-5"]["photos"] == t["gpt-6-astra"]["photos"] == 1     # the same photos for both


def test_no_anthropic_credential_stops_before_anything_is_logged(tmp_path, monkeypatch):
    lab, items = _lab(tmp_path)
    for k in ("NEST_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(RuntimeError):
        dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(50), log=_quiet)
    assert dr._lines(lab, dr.CALLS_FILE) == []
    assert dr._free_failure(TypeError("Could not resolve authentication method"))


def test_the_handbook_rule_on_presence_stays_for_a_listing_the_human_labeled():
    text = dr.handbook_text(worked=False)
    assert 'only presence counts as "present"' in text and "never proves an absence" in text


def test_a_question_that_is_not_a_string_is_reported_not_raised():
    bad = _ok_photo(1, answers=[{"question": ["dishwasher"], "value": "present", "cue": "c"},
                                {"question": "room_in_full", "value": ["x"], "cue": "c"}])
    problems = dr.check_submission(dict(SUBMIT, photos=[bad]), 1)
    assert any("is not a question" in x for x in problems) and any("is not an answer" in x for x in problems)


def test_read_deep_resumes_by_its_own_runs_complete_readings(tmp_path, monkeypatch, capsys):
    lab, items = _lab(tmp_path)
    script = _script()
    whole = ([("submit_reading", dict(SUBMIT, photos=[_photo(n) for n in (1, 2, 3)]))], "tool_use")
    half = ([("submit_reading", dict(SUBMIT, photos=[_photo(1), _photo(2)]))], "tool_use")
    queue, made = [], []

    def fake_reader(model, client=None):
        f = FakeAnthropic([queue.pop(0)] + [Timeout("lost")])
        made.append(f)
        return dr.AnthropicReader(model, f)

    monkeypatch.setattr(dr, "make_reader", fake_reader)
    base = ["read-deep", "--out", str(lab), "--listing", "t:7", "--models", "claude-opus-5-5", "--cap", "20",
            "--confirm"]
    queue.append(whole)
    script.main(base + ["--run", "R"])
    queue.append(whole)
    script.main(base + ["--run", "S"])                 # a later run reads it too
    script.main(base + ["--run", "R"])                 # R is done with it: nothing sent
    assert len(made) == 2 and "already done in this run: 1" in capsys.readouterr().out
    queue.append(half)                                  # run K: kept incomplete (PHOTO 3 missing, then lost)
    script.main(base + ["--run", "K"])
    queue.append(whole)
    script.main(base + ["--run", "K"])                 # read again
    assert len(made) == 4 and "kept incomplete, to be read again: 1" in capsys.readouterr().out


# --- D32: the Human's rulings -------------------------------------------------------------------------------------
def test_two_areas_travel_from_the_reading_and_the_form_into_the_label():
    j = ll.clean_judgments({"area_m2": [20, 28], "area_seen_m2": [12, 15]})
    assert j["area_seen_m2"] == [12.0, 15.0] and j["area_seen_sqft"] == [130, 160] and j["area_m2"] == [20.0, 28.0]
    form = ll.judgments_from_form({"seen_lo": "12", "seen_hi": "15", "area_lo": "20", "area_hi": "28"})
    assert form["area_seen_m2"] == [12.0, 15.0] and form["area_m2"] == [20.0, 28.0]
    assert "area_seen_m2" in dr.submit_schema()["properties"]["photos"]["items"]["required"]
    label = dr.to_label({}, _ok_photo(1, area_seen_m2=[12, 15]))
    assert label["judgments"]["area_seen_m2"] == [12.0, 15.0]
    assert any("area_seen_m2" in x for x in dr.check_submission(dict(SUBMIT, photos=[_ok_photo(1, area_seen_m2=[9])]), 1))


def test_the_rulings_reach_every_reading_even_of_a_listing_the_human_labeled():
    for worked in (True, False):
        text = dr.system_text(worked=worked)
        assert "The Human's rulings" in text and "count this room's windows only" in text and "wall_close" in text
    assert "D32" in dr.contract_text() and "area_seen_m2" in dr.contract_text()
    assert "not another room's" in ll.QUESTION_TEXT["windows"]



def test_a_paid_claude_zoom_round_is_never_stranded_by_its_reserve(tmp_path):
    """Review round 4: with any fixed cap, a Claude listing either never starts or ends with a saved reading."""
    lab, items = _lab(tmp_path)
    zoom = ("zoom", {"photo": 1, "box": [0, 0, 500, 500], "why": "floor"})
    whole = ([("submit_reading", dict(SUBMIT, photos=[_photo(n) for n in (1, 2, 3)]))], "tool_use")
    probe = FakeAnthropic([([zoom], "tool_use"), whole])
    dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="probe", budget=dr.Budget(50), client=probe,
                    log=_quiet)
    first = [c for c in dr._lines(lab, dr.CALLS_FILE) if c["event"] == "send" and c["run"] == "probe"][0]["worst_usd"]
    for k in range(1, 40):
        cap = first * (1 + k * 0.1)
        run = "cap%d" % k
        fake = FakeAnthropic([([zoom], "tool_use"), whole, whole])
        try:
            out = dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run=run, budget=dr.Budget(cap), client=fake,
                                  log=_quiet)
        except dr.SpendCapReached:
            out = None
        sent = [c for c in dr._lines(lab, dr.CALLS_FILE) if c["event"] == "send" and c["run"] == run]
        if out is None:
            assert sent == [], (cap, "stopped after paying")             # refused before anything was paid
        else:
            assert out["status"] == "ok", (cap, out)


# --- D33 / D34 ----------------------------------------------------------------------------------------------------
def test_the_proposed_dimensions_are_approved():
    assert ll.PROPOSED_DIMS == () and ll.SCORE_DIMS["storage"][0] == "Storage"


def test_a_blind_set_photo_shows_no_prefill_and_its_save_records_none(repo, tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from nest.web.app import app

    lab, items = _lab(tmp_path)
    monkeypatch.setenv(ll.ENV, str(lab))
    item = [i for i in items if i["key"] == "t:100"][0]
    ll.save_claude_label(lab, item, dr.to_label(item, _ok_photo(1, description="CLAUDE PREFILL")), "claude-opus-5-5",
                         run="cc")
    ll.save_claude_listing(lab, "t", 7, dr.to_summary(dict(SUBMIT["listing"], verdict="CLAUDE LISTING")),
                           "claude-opus-5-5", run="cc")
    (lab / ll.BLIND_SET_FILE).write_text(json.dumps({"keys": ["t:100"], "listings": [["t", 7]]}), encoding="utf-8")
    with TestClient(app) as c:
        page = c.get("/develop/photo-lab/item", params={"key": "t:100"}).text
        assert "CLAUDE PREFILL" not in page and "CLAUDE LISTING" not in page and "blind set" in page
        other = c.get("/develop/photo-lab/item", params={"key": "t:101"}).text      # same listing: hidden too
        assert "CLAUDE LISTING" not in other
        index = c.get("/develop/photo-lab", params={"show": "blind"}).text
        assert "key=t%3A100" in index and "key=t%3A101" not in index
        r = c.post("/develop/photo-lab/item", data={"key": "t:100", "base": "", "shown_none": "1", "shown_hidden": "1",
                                                   "photo_class": "unit_room", "room": "studio_main",
                                                   "description": "from scratch", "touched": "class,room,description"},
                   follow_redirects=False)
    assert r.status_code == 303
    rec = ll.latest_labels(lab)["t:100"]
    assert "shown" not in rec and rec["human"]["touched"] == ["class", "description", "room"]
    _read_both(lab, items)
    dr.reveal(lab)
    with TestClient(app) as c:                         # revealed: the pre-fill comes back
        assert "CLAUDE PREFILL" in c.get("/develop/photo-lab/item", params={"key": "t:100"}).text



def test_cc_import_keeps_the_readers_original_beside_a_verified_reading(tmp_path):
    lab, items = _lab(tmp_path)
    work, manifest = _pack(tmp_path, lab, "t:7")
    out = manifest[0]["out"]
    _write(out + ".reader.json", dict(SUBMIT, photos=[_ok_photo(n, description="reader %d" % n) for n in (1, 2, 3)]))
    _write(out, dict(SUBMIT, photos=[_ok_photo(n, description="verified %d" % n) for n in (1, 2, 3)]))
    _script().main(["cc-import", "--out", str(lab), "--work", str(work), "--run", "cc"])
    rec = dr._lines(lab, "claude_submissions.jsonl")[-1]
    assert rec["via"] == "claude-code reader + verifier"
    assert rec["reader_submission"]["photos"][0]["description"] == "reader 1"
    assert ll.latest_claude(lab)["t:100"]["label"]["description"] == "verified 1"


# --- the self-review patrol (2026-11-23) --------------------------------------------------------------------------
def test_a_vote_cast_with_claudes_prefill_on_the_page_is_never_counted_blind(repo, tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from nest.web.app import app

    lab, items = _lab(tmp_path)
    monkeypatch.setenv(ll.ENV, str(lab))
    _read_both(lab, items)
    item = [i for i in items if i["key"] == "t:100"][0]
    ll.save_claude_label(lab, item, dr.to_label(item, _ok_photo(1, description="CLAUDE PREFILL")), "claude-opus-5-5",
                         run="cc")
    with TestClient(app) as c:
        for key in ("t:100", "t:101"):                       # t:100 shows Claude's pre-fill, t:101 shows none
            page = c.get("/develop/photo-lab/item", params={"key": key}).text
            assert ("recorded as cast with the pre-fill" in page) == (key == "t:100")
            _pair, _recs, ids = dr.current_pair(lab, key)
            r = c.post("/develop/photo-lab/vote", data={"key": key, "choice": "A", "a_id": ids["A"],
                                                        "b_id": ids["B"]}, follow_redirects=False)
            assert r.status_code == 303
    votes = dr.latest_votes(lab)
    assert votes["t:100"]["blind"] is False and votes["t:100"]["prefill_visible"] is True
    assert votes["t:101"]["blind"] is True and votes["t:101"]["prefill_visible"] is False
    t = dr.tally(lab)
    assert t["n"] == 1 and t["with_prefill"] == 1 and t["sighted"] == 0


def test_a_repack_moves_the_readers_original_aside_and_an_older_original_is_never_attached(tmp_path):
    import os

    lab, items = _lab(tmp_path)
    work, manifest = _pack(tmp_path, lab, "t:7")
    out = manifest[0]["out"]
    _write(out + ".reader.json", dict(SUBMIT, photos=[_ok_photo(n, description="reader %d" % n) for n in (1, 2, 3)]))
    _write(out, dict(SUBMIT, photos=[_ok_photo(n, description="verified %d" % n) for n in (1, 2, 3)]))
    _script().main(["cc-import", "--out", str(lab), "--work", str(work), "--run", "cc1"])
    assert dr._lines(lab, "claude_submissions.jsonl")[-1]["via"] == "claude-code reader + verifier"
    work, manifest = _pack(tmp_path, lab, "t:7")              # read again, by a reader alone this time
    assert not os.path.exists(out + ".reader.json")           # moved aside with the old reading
    _write(out, dict(SUBMIT, photos=[_ok_photo(n, description="alone %d" % n) for n in (1, 2, 3)]))
    _script().main(["cc-import", "--out", str(lab), "--work", str(work), "--run", "cc2"])
    rec = dr._lines(lab, "claude_submissions.jsonl")[-1]
    assert rec["via"] == "claude-code" and "reader_submission" not in rec
    # an original put back from before the pack is named and left out, never presented as this reading's
    _write(out + ".reader.json", dict(SUBMIT, photos=[_ok_photo(n) for n in (1, 2, 3)]))
    old = manifest[0]["packed_at"] - 3600
    os.utime(out + ".reader.json", (old, old))
    _script().main(["cc-import", "--out", str(lab), "--work", str(work), "--run", "cc3"])
    rec = dr._lines(lab, "claude_submissions.jsonl")[-1]
    assert rec["via"] == "claude-code" and "reader_submission" not in rec and rec["reader_submission_ignored"]


def test_a_blind_set_photo_without_a_pair_gets_its_prefill_back_after_the_reveal(repo, tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from nest.web.app import app

    lab, items = _lab(tmp_path)
    monkeypatch.setenv(ll.ENV, str(lab))
    item = [i for i in items if i["key"] == "t:100"][0]
    ll.save_claude_label(lab, item, dr.to_label(item, _ok_photo(1, description="CLAUDE PREFILL")), "claude-opus-5-5",
                         run="cc")
    (lab / ll.BLIND_SET_FILE).write_text(json.dumps({"keys": ["t:100"], "listings": [["t", 7]]}), encoding="utf-8")
    fake = FakeAnthropic([([("submit_reading", dict(SUBMIT, photos=[_photo(n) for n in (1, 2, 3)]))], "tool_use")])
    dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(50), client=fake, log=_quiet)
    with TestClient(app) as c:                                 # one model read it: no pair, still before a reveal
        assert "CLAUDE PREFILL" not in c.get("/develop/photo-lab/item", params={"key": "t:100"}).text
        dr.reveal(lab)
        assert "CLAUDE PREFILL" in c.get("/develop/photo-lab/item", params={"key": "t:100"}).text


def test_a_wrongly_shaped_blind_set_file_is_no_blind_set_and_the_link_shows_only_with_one(repo, tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from nest.web.app import app

    lab, items = _lab(tmp_path)
    monkeypatch.setenv(ll.ENV, str(lab))
    with TestClient(app) as c:
        assert "show=blind" not in c.get("/develop/photo-lab").text          # none (D35 retired it): no link
        for bad in ([1, 2], {"listings": [7]}, {"keys": "t:100"}, "x"):
            (lab / ll.BLIND_SET_FILE).write_text(json.dumps(bad), encoding="utf-8")
            assert ll.blind_set(lab) == {"keys": [], "listings": []}
            assert c.get("/develop/photo-lab/item", params={"key": "t:100"}).status_code == 200
        (lab / ll.BLIND_SET_FILE).write_text(json.dumps({"keys": ["t:100"], "listings": [["t", 7]]}), encoding="utf-8")
        assert "show=blind" in c.get("/develop/photo-lab").text


def test_the_area_seen_problem_names_its_field_and_a_part_larger_than_the_room_is_reported():
    problems = dr.check_submission(dict(SUBMIT, photos=[_ok_photo(1, area_seen_m2="big")]), 1)
    assert any("area_seen_m2 must be" in p for p in problems)
    assert not any("area_m2 must be" in p for p in problems)
    problems = dr.check_submission(dict(SUBMIT, photos=[_ok_photo(1, area_seen_m2=[30, 35], area_m2=[10, 20])]), 1)
    assert any("never larger than the room" in p for p in problems)
    assert dr.check_submission(dict(SUBMIT, photos=[_ok_photo(1, area_seen_m2=[20, 26], area_m2=[25, 30])]), 1) == []


def test_a_data_folder_itself_is_refused(tmp_path):
    with pytest.raises(SystemExit):
        _script()._refuse_live(str(tmp_path / "data"))
    _script()._refuse_live(str(tmp_path / "data_test" / "lab"))


def test_hub_build_leaves_the_hubs_own_files_out_and_hub_pull_appends_only_their_new_lines(tmp_path, capsys):
    lab, items = _lab(tmp_path, human={"t:100": {"description": "mine"}})
    rows = [json.loads(x) for x in (lab / "items_t.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    rows[0]["image"]["url"] = "https://photos.zillowstatic.com/fp/abc123-cc_ft_384.webp"
    (lab / "items_t.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    (lab / dr.VOTES_FILE).write_text(json.dumps({"event": "reveal", "at": "x"}) + "\n", encoding="utf-8")
    (lab / dr.BLIND_FILE).write_text(json.dumps({"salt": "s"}), encoding="utf-8")
    out = tmp_path / "hub"
    _script().main(["hub-build", "--out", str(lab), "--to", str(out)])
    assert {p.name for p in out.iterdir()} == {"items_t.jsonl"}
    first = json.loads((out / "items_t.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert "local" not in first["image"] and first["image"]["url"].endswith("-uncropped_scaled_within_1536_1152.webp")
    assert all("local" not in p for p in first["listing"]["photos"])
    seed = tmp_path / "seed"
    _script().main(["hub-build", "--out", str(lab), "--to", str(seed), "--seed"])
    assert {"labels.jsonl", "blind_votes.jsonl", "blind.json"} <= {p.name for p in seed.iterdir()}
    with pytest.raises(SystemExit):
        _script().main(["hub-build", "--out", str(lab), "--to", str(lab)])
    # the hub labeled one more photo: pulled, appended
    mine = (lab / ll.LABELS_FILE).read_text(encoding="utf-8")
    hub_line = json.dumps({"key": "t:101", "human": {"description": "on the hub"}, "saved_at": "2026-11-24T00:00:00Z"})
    (seed / ll.LABELS_FILE).write_text(mine + hub_line + "\n", encoding="utf-8")
    _script().main(["hub-pull", "--out", str(lab), "--hub", str(seed)])
    assert (lab / ll.LABELS_FILE).read_text(encoding="utf-8") == mine + hub_line + "\n"
    _script().main(["hub-pull", "--out", str(lab), "--hub", str(seed)])        # again: nothing new
    assert (lab / ll.LABELS_FILE).read_text(encoding="utf-8") == mine + hub_line + "\n"
    # both sides wrote: refused, nothing written
    with open(lab / ll.LABELS_FILE, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"key": "t:102", "human": {}, "saved_at": "2026-11-25T00:00:00Z"}) + "\n")
    before = (lab / ll.LABELS_FILE).read_bytes()
    with open(seed / ll.LABELS_FILE, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"key": "t:200", "human": {}, "saved_at": "2026-11-25T01:00:00Z"}) + "\n")
    with pytest.raises(SystemExit):
        _script().main(["hub-pull", "--out", str(lab), "--hub", str(seed)])
    assert (lab / ll.LABELS_FILE).read_bytes() == before


# --- the patrol fix, reviewed (2026-11-24) ------------------------------------------------------------------------
def test_an_older_vote_cast_after_the_d35_marker_over_a_claude_label_is_not_blind(tmp_path):
    lab, items = _lab(tmp_path)
    _read_both(lab, items)
    item = [i for i in items if i["key"] == "t:100"][0]
    ll.save_claude_label(lab, item, dr.to_label(item, _ok_photo(1)), "claude-opus-5-5", run="cc")
    dr._append(lab, dr.VOTES_FILE, {"event": dr.PREFILL_EVENT, "at": dr.stamp()})
    for key in ("t:100", "t:101"):                 # an older line: no prefill_visible field, blind as it was saved
        pair, _recs, ids = dr.current_pair(lab, key)
        dr._append(lab, dr.VOTES_FILE, {"key": key, "at": dr.stamp(), "choice": "A", "note": "", "a": pair["A"],
                                        "b": pair["B"], "a_id": ids["A"], "b_id": ids["B"], "blind": True})
    t = dr.tally(lab)
    assert t["with_prefill"] == 1 and t["n"] == 1             # t:100 had Claude's label; t:101 had none


def test_a_vote_with_only_claudes_listing_summary_or_a_label_over_claude_is_not_blind(repo, tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from nest.web.app import app

    lab, items = _lab(tmp_path)
    monkeypatch.setenv(ll.ENV, str(lab))
    _read_both(lab, items)
    ll.save_claude_listing(lab, "t", 7, dr.to_summary(dict(SUBMIT["listing"], verdict="CLAUDE LISTING")),
                           "claude-opus-5-5", run="cc")
    with TestClient(app) as c:
        _pair, _recs, ids = dr.current_pair(lab, "t:100")
        assert "recorded as cast with the pre-fill" in c.get("/develop/photo-lab/item", params={"key": "t:100"}).text
        c.post("/develop/photo-lab/vote", data={"key": "t:100", "choice": "A", "a_id": ids["A"], "b_id": ids["B"]})
    assert dr.latest_votes(lab)["t:100"]["prefill_visible"] is True
    # a lab with no Claude words at all; a label the Human saved over Claude's pre-fill still carries them
    lab2, items2 = _lab(tmp_path / "two")
    monkeypatch.setenv(ll.ENV, str(lab2))
    _read_both(lab2, items2)
    with open(lab2 / ll.LABELS_FILE, "a", encoding="utf-8") as fh:
        human = {"description": "mine", "touched": [], "notes": {}, "answers": {}, "rooms": [], "note": ""}
        fh.write(json.dumps({"key": "t:100", "human": human, "shown_source": "claude",
                             "saved_at": "2026-11-24T00:00:00Z"}) + "\n")
    with TestClient(app) as c:
        _pair, _recs, ids = dr.current_pair(lab2, "t:100")
        assert "recorded as cast with the pre-fill" in c.get("/develop/photo-lab/item", params={"key": "t:100"}).text
        r = c.post("/develop/photo-lab/vote", data={"key": "t:100", "choice": "B", "a_id": ids["A"],
                                                    "b_id": ids["B"]}, follow_redirects=False)
        assert r.status_code == 303
    assert dr.latest_votes(lab2)["t:100"]["blind"] is False


def test_the_api_reader_sends_back_a_part_larger_than_its_room(tmp_path):
    lab, items = _lab(tmp_path)
    wrong = dict(SUBMIT, photos=[_ok_photo(1, area_seen_m2=[30, 35], area_m2=[10, 20]), _ok_photo(2), _ok_photo(3)])
    fixed = dict(SUBMIT, photos=[_ok_photo(1), _ok_photo(2), _ok_photo(3)])
    fake = FakeAnthropic([([("submit_reading", wrong)], "tool_use"), ([("submit_reading", fixed)], "tool_use")])
    out = dr.read_listing(lab, items, "t", 7, "claude-opus-5-5", run="r1", budget=dr.Budget(50), client=fake,
                          log=_quiet)
    assert out["status"] == "ok" and out["rounds"] == 2
    back = fake.requests[1]["messages"][-1]["content"][0]
    assert "never larger than the room" in back["content"][0]["text"]
    assert dr.area_conflicts(fixed, 3) == [] and len(dr.area_conflicts(wrong, 3)) == 1


def test_the_listing_total_problem_names_its_field():
    sub = dict(SUBMIT, photos=[_ok_photo(1)], listing=dict(SUBMIT["listing"], total_area_m2="big"))
    assert any("total_area_m2 must be" in p for p in dr.check_submission(sub, 1))


def test_hub_build_refuses_a_folder_that_is_not_empty(tmp_path):
    lab, items = _lab(tmp_path, human={"t:100": {"description": "mine"}})
    out = tmp_path / "hub"
    _script().main(["hub-build", "--out", str(lab), "--to", str(out), "--seed"])
    with pytest.raises(SystemExit):             # the seed's labels would ride along into a later upload
        _script().main(["hub-build", "--out", str(lab), "--to", str(out)])
    assert (out / ll.LABELS_FILE).is_file() and len(list(out.iterdir())) >= 2
