"""G15.3 — which preferences a like/reject reason "mentions" (pre-existing since G0).

Load-bearing:
- a reason credits a preference only when it says one of that preference's own words: the
  G0 matcher took every label word as a substring, so "laundry in the building" also
  credited "Elevator building" (a bigger nudge and a false "you mentioned it" in Memory);
- every seeded preference has an explicit keyword list, and each keyword is matched as a
  whole word, case-insensitively ("lift" never matches "uplifting");
- a match inside a longer phrase belongs to the phrase ("rent stabilized" is not the budget);
- a custom (non-seeded) preference still matches by the distinctive words of its label;
- the multipliers and the like/reject semantics are unchanged.

Review follow-up (after 5996dfe):
- a word with other everyday meanings is not a keyword on its own: an application, amenity or
  move-in "fee" is not the broker fee, a gas or fire "station" is not the subway, a "pet peeve"
  is not a pet, "cheap finishes" are not the budget; idioms such as "cat-calling" and
  "lift-and-shift" name nothing;
- common inflections are keywords ("dishwashers", "dryers", "lighting", "budgets"), and an
  English word written flush against Chinese text is still a whole word;
- the pinned KEYWORDS table equals the code's table term for term, and every term is tested;
- the longest-match rule is one O(n log n) sweep (it was quadratic), and a reason is cut to
  REASON_MAX_CHARS at a word boundary before it is stored or read.
"""
import time
import pytest

from nest import feedback, seed, services
from nest.models import Listing, Preference

SEEDED = seed.default_preferences()


def _mentions(reason, prefs=SEEDED):
    return feedback.reason_mentions(reason, prefs)


# ---------------------------------------------------------------------------
# The reported false attribution
# ---------------------------------------------------------------------------
def test_laundry_in_the_building_no_longer_credits_the_elevator():
    assert _mentions("laundry in the building") == {"laundry"}
    assert _mentions("Laundry in the building, great unit, good place, not the room") == {"laundry"}


@pytest.mark.parametrize("reason", [
    "nice building", "the unit is good", "no", "not the apartment for me", "great place",
    "the room is small", "it is in a good building with a nice unit",
])
def test_generic_words_credit_nothing(reason):
    assert _mentions(reason) == set()


# ---------------------------------------------------------------------------
# Each seeded preference is named by its own words
# ---------------------------------------------------------------------------
KEYWORDS = {
    "elevator": ["elevator", "elevators", "lift"],
    "laundry": ["laundry", "washer", "washers", "dryer", "dryers", "w/d"],
    "dishwasher": ["dishwasher", "dishwashers", "dish washer"],
    "natural_light": ["light", "lighting", "natural lights", "sunny", "sunlight", "bright", "windows"],
    "cat_friendly": ["cat", "cats", "pets", "cat-friendly", "pet-friendly", "pet policy", "pet fee",
                     "pet rent", "pet deposit"],
    "near_subway": ["subway", "subways", "subway station", "train", "trains", "train station",
                    "commute", "commutes", "commuting"],
    "rent_stabilized": ["rent-stabilized", "rent-stabilised", "rent-stabilization",
                        "rent-stabilisation", "stabilized", "stabilised", "stabilization",
                        "stabilisation"],
    "no_broker_fee": ["broker", "brokers", "broker fee", "no-fee"],
    "within_budget": ["budget", "budgets", "price", "prices", "priced", "overpriced", "pricey",
                      "expensive", "cheaper", "afford", "affordable", "rent"],
    "high_walkup": ["walk-up", "walkup", "stairs"],
    "no_bedroom_window": ["window", "windowless"],
    "ground_floor_busy_street": ["ground floor", "busy street", "street noise"],
}


def test_every_seeded_preference_has_an_explicit_keyword_list():
    assert {p.key for p in SEEDED} == set(feedback._SEEDED_TERMS) == set(KEYWORDS)


def test_the_pinned_keyword_table_equals_the_code_term_for_term():
    # Removing, adding or misspelling any term in feedback._SEEDED_TERMS turns this red.
    in_code = {k: sorted(v) for k, v in feedback._SEEDED_TERMS.items()}
    assert in_code == {k: sorted(v) for k, v in KEYWORDS.items()}


@pytest.mark.parametrize("key,word", [(k, w) for k, words in feedback._SEEDED_TERMS.items()
                                      for w in words])
def test_each_seeded_preference_is_matched_by_its_keywords(key, word):
    assert _mentions(f"honestly the {word} decided it") == {key}
    assert _mentions(f"{word.upper()}!") == {key}                 # case-insensitive


@pytest.mark.parametrize("reason,key", [
    ("it's rent stabilized", "rent_stabilized"),        # a space matches the listed hyphen
    ("rent stabilised, I think", "rent_stabilized"),
    ("rent stabilization matters", "rent_stabilized"),
    ("no fee, finally", "no_broker_fee"),
    ("pet friendly landlord", "cat_friendly"),
    ("the no-fee part", "no_broker_fee"),
])
def test_a_space_or_a_hyphen_inside_a_phrase_matches_either(reason, key):
    assert _mentions(reason) == {key}


# ---------------------------------------------------------------------------
# Whole words only
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("reason", [
    "such an uplifting vibe",          # lift
    "a catalog of scattered details",  # cat
    "delightful and enlightening",     # light
    "the parent company, current rental terms",  # rent
    "free coffee in the lobby",        # fee
    "carpet everywhere",               # pet
    "the elevatorless stair",          # elevator (and not "stairs")
    "subwaycard",                      # subway
    "brightest",                       # bright
    "unaffordable",                    # afford
])
def test_a_keyword_inside_a_longer_word_is_not_a_mention(reason):
    assert _mentions(reason) == set()


def test_a_word_next_to_punctuation_is_still_a_mention():
    assert _mentions("elevator, laundry; dishwasher.") == {"elevator", "laundry", "dishwasher"}
    assert _mentions("(lift)") == {"elevator"}
    assert _mentions("in-unit w/d!") == {"laundry"}


def test_dishwasher_does_not_credit_laundry_through_washer():
    assert _mentions("love the dishwasher") == {"dishwasher"}


def test_a_match_inside_a_longer_phrase_belongs_to_the_phrase():
    assert _mentions("it's rent-stabilized") == {"rent_stabilized"}
    assert _mentions("it's rent stabilized") == {"rent_stabilized"}
    assert _mentions("the rent is too high") == {"within_budget"}
    assert _mentions("the rent is fine and it is stabilized") == {"within_budget", "rent_stabilized"}


# ---------------------------------------------------------------------------
# Words with other everyday meanings name nothing on their own (review follow-up)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("reason", [
    "the $300/month amenity fee is ridiculous",   # not the broker fee
    "application fee is only $20",
    "move-in fees are crazy",
    "the gas station next door",                  # not the subway
    "fire station across the street",
    "the police station",
    "the stations are far",
    "pet peeve: the carpet",                      # not a pet
    "a pet project of the landlord",
    "a cat-calling street corner",                # not a cat
    "cat calls from the corner",
    "kind of a lift-and-shift reno",              # not an elevator
    "a cheap face-lift of a reno",
    "cheap finishes",                             # not the budget
])
def test_a_word_with_another_everyday_meaning_is_not_a_mention(reason):
    assert _mentions(reason) == set()


def test_the_same_words_in_their_preference_sense_are_still_mentions():
    assert _mentions("no broker fee please") == {"no_broker_fee"}
    assert _mentions("the subway station is close") == {"near_subway"}
    assert _mentions("pet rent is $50") == {"cat_friendly"}         # not the budget's "rent"
    assert _mentions("my cats would love it") == {"cat_friendly"}
    assert _mentions("the lift is broken") == {"elevator"}
    assert _mentions("amenity fee on top of rent") == {"within_budget"}   # the rent, not the fee


@pytest.mark.parametrize("reason,keys", [
    ("great lighting", {"natural_light"}),
    ("natural lights everywhere", {"natural_light"}),
    ("no dishwashers in the unit", {"dishwasher"}),
    ("the dish washer is new", {"dishwasher"}),        # not laundry's "washer"
    ("budgets are tight", {"within_budget"}),
    ("overpriced for the block", {"within_budget"}),
    ("dryers in the basement", {"laundry"}),
    ("the washers are broken", {"laundry"}),
    ("long commutes", {"near_subway"}),
    ("it's rent-stabilised", {"rent_stabilized"}),     # British spelling, not the budget
])
def test_common_inflections_are_mentions(reason, keys):
    assert _mentions(reason) == keys


@pytest.mark.parametrize("reason,keys", [
    # English words written flush against Chinese characters (escaped: I8 keeps files English)
    ("\u6709elevator\u5417", {"elevator"}),
    ("\u6ca1\u6709dishwasher", {"dishwasher"}),
    ("sunlight\u5f88\u597d", {"natural_light"}),
    ("\u6709catalog", set()),                          # still whole ASCII words only
])
def test_an_english_word_next_to_chinese_text_is_a_whole_word(reason, keys):
    assert _mentions(reason) == keys


# ---------------------------------------------------------------------------
# The longest-match rule: a linear-ish sweep, same answers as the pairwise rule
# ---------------------------------------------------------------------------
def _pairwise_reference(reason, prefs=SEEDED):
    """The rule as first written (5996dfe), pairwise and quadratic, plus the idioms."""
    text = reason.lower()
    hits = []
    for pref in prefs:
        for term in feedback._mention_terms(pref):
            hits += [(m.start(), m.end(), pref.key) for m in feedback._term_pattern(term).finditer(text)]
    for idiom in feedback._NAMES_NOTHING:
        hits += [(m.start(), m.end(), None) for m in feedback._term_pattern(idiom).finditer(text)]
    return {k for s, e, k in hits if k is not None
            and not any(s2 <= s and e <= e2 and (e2 - s2) > (e - s) for s2, e2, _ in hits)}


@pytest.mark.parametrize("reason", [
    "it's rent-stabilized and the rent is fine", "rent stabilization, rent, stabilized",
    "the dish washer and the washer/dryer", "pet rent, pet fee, no pets, cats",
    "a face-lift reno with a lift", "cat calls, a cat, a cat-friendly landlord",
    "no broker fee, no-fee, brokers", "ground floor on a busy street with street noise",
    "the subway station and the train station, a long commute",
    "windows, a window, windowless bedroom, natural lights",
])
def test_the_sweep_gives_the_same_answer_as_the_pairwise_rule(reason):
    assert _mentions(reason) == _pairwise_reference(reason)


def test_a_huge_reason_is_matched_in_about_linear_time():
    # Pairwise, 80,000 characters took ~9 s through the public feedback route (blocking the
    # single worker); the sweep takes well under a second.
    started = time.perf_counter()
    assert _mentions("rent " * 16000) == {"within_budget"}
    assert time.perf_counter() - started < 2.0


# ---------------------------------------------------------------------------
# A reason is one line: cut at a word boundary before it is stored or read
# ---------------------------------------------------------------------------
def test_a_short_reason_is_only_trimmed():
    assert feedback.clip_reason("  laundry in the building  ") == "laundry in the building"
    assert feedback.clip_reason(None) == ""
    exact = "x" * feedback.REASON_MAX_CHARS
    assert feedback.clip_reason(exact) == exact


def test_a_long_reason_is_cut_at_a_word_boundary_and_says_so():
    long_reason = "word " * 99 + "catalog is long " * 200
    clipped = feedback.clip_reason(long_reason)
    assert len(clipped) <= feedback.REASON_MAX_CHARS
    assert clipped.endswith("word…")             # the half word "cata" is dropped, not kept
    assert _mentions(clipped) == set()                # so it never reads as "cat"
    one_word = "a" * (feedback.REASON_MAX_CHARS * 2)
    assert len(feedback.clip_reason(one_word)) == feedback.REASON_MAX_CHARS


# ---------------------------------------------------------------------------
# Custom (non-seeded) preferences fall back to their label words
# ---------------------------------------------------------------------------
def test_a_custom_preference_still_matches_by_its_label_words():
    balcony = Preference(key="outdoor_space", label="Private outdoor space / balcony",
                         tier="nice", weight=2.0)
    dog = Preference(key="dog_ok", label="Dog-friendly", tier="nice", weight=2.0)
    prefs = SEEDED + [balcony, dog]
    assert _mentions("loved the balcony", prefs) == {"outdoor_space"}
    assert _mentions("OUTDOOR seating", prefs) == {"outdoor_space"}
    assert _mentions("my dog would hate it", prefs) == {"dog_ok"}
    # generic label words ("space", "friendly") and substrings never credit it
    assert _mentions("not enough space", prefs) == set()
    assert _mentions("a friendly doorman", prefs) == set()
    assert _mentions("balconyless", prefs) == set()


def test_a_custom_preference_with_only_generic_label_words_is_never_credited():
    vague = Preference(key="nice_place", label="A good place", tier="nice", weight=1.0)
    assert _mentions("a good place", [vague]) == set()


# ---------------------------------------------------------------------------
# End to end: weights and the Memory text
# ---------------------------------------------------------------------------
def _listing(repo, **overrides):
    data = dict(
        title="Reason test", rent=3000, is_no_fee=True, laundry="in_building",
        walkup_or_elevator="elevator", is_rent_stabilized=True,
        attributes={"subway_walk_min": 5, "good_light": True, "has_bedroom_window": True,
                    "ground_floor_busy_street": False, "cat_friendly": False,
                    "dishwasher": False},
    )
    data.update(overrides)
    listing = Listing(**data)
    listing.id = repo.add_listing(listing)
    services.score_and_store(repo, listing)
    return listing


def _weight_notes(repo):
    return {d.payload["pref"]: d for d in repo.list_decisions(limit=500)
            if d.event_type == "weight_change"}


def test_a_like_with_the_laundry_reason_nudges_only_laundry_harder(repo):
    seed.ensure_seeded(repo)
    listing = _listing(repo)
    before = {p.key: p.weight for p in repo.list_preferences()}

    result = feedback.apply_feedback(repo, listing.id, "like", "laundry in the building")
    after = {p.key: p.weight for p in repo.list_preferences()}

    # the multipliers are unchanged: cited 1.25, satisfied-but-not-cited 1.12
    assert after["laundry"] == round(before["laundry"] * 1.25, 3)
    assert after["elevator"] == round(before["elevator"] * 1.12, 3)
    notes = _weight_notes(repo)
    assert notes["laundry"].payload["cited"] is True
    assert "(you mentioned it)" in notes["laundry"].summary
    assert notes["elevator"].payload["cited"] is False
    assert "mentioned" not in notes["elevator"].summary
    assert [c["pref"] for c in result["changes"] if c["cited"]] == ["In-unit or in-building laundry"]


def test_memory_only_names_the_preferences_actually_mentioned(repo):
    seed.ensure_seeded(repo)
    listing = _listing(repo, walkup_or_elevator="walkup", laundry="none", floor=2)
    before = {p.key: p.weight for p in repo.list_preferences()}

    feedback.apply_feedback(repo, listing.id, "reject", "no elevator, not a good building")
    after = {p.key: p.weight for p in repo.list_preferences()}

    assert after["elevator"] == round(before["elevator"] * 1.50, 3)   # failed + cited
    assert after["laundry"] == round(before["laundry"] * 1.22, 3)     # failed, not cited
    mentioned = [d for d in repo.list_decisions(limit=500)
                 if d.event_type == "weight_change" and "(you mentioned it)" in d.summary]
    assert [d.payload["pref"] for d in mentioned] == ["elevator"]
    assert all(d.payload["cited"] is False for d in _weight_notes(repo).values()
               if d.payload["pref"] != "elevator")


def test_a_reason_that_names_nothing_marks_nothing_as_mentioned(repo):
    seed.ensure_seeded(repo)
    listing = _listing(repo)
    feedback.apply_feedback(repo, listing.id, "like", "a good unit in a nice building")
    assert all("mentioned" not in d.summary for d in repo.list_decisions(limit=500)
               if d.event_type == "weight_change")


@pytest.mark.parametrize("reason,pref", [
    ("the $300/month amenity fee is ridiculous", "no_broker_fee"),
    ("the gas station next door", "near_subway"),
])
def test_a_reject_for_another_fee_or_station_moves_no_satisfied_preference(repo, reason, pref):
    # The listing is no-fee and 5 min from the subway, so both dimensions are satisfied: a
    # reject only moves them when the reason names them (the cited-only nudge). It does not.
    seed.ensure_seeded(repo)
    listing = _listing(repo)
    before = {p.key: p.weight for p in repo.list_preferences()}

    feedback.apply_feedback(repo, listing.id, "reject", reason)
    after = {p.key: p.weight for p in repo.list_preferences()}

    assert after[pref] == before[pref]
    assert not [d for d in repo.list_decisions(limit=500)
                if d.event_type == "weight_change" and "(you mentioned it)" in d.summary]


def test_apply_feedback_stores_and_logs_the_clipped_reason(repo):
    seed.ensure_seeded(repo)
    listing = _listing(repo)
    feedback.apply_feedback(repo, listing.id, "save", "rent " * 16000)
    stored = repo.list_feedback(listing.id)[0].reason
    assert len(stored) <= feedback.REASON_MAX_CHARS and stored.endswith("…")
    logged = [d for d in repo.list_decisions(limit=50) if d.event_type == "feedback"][0]
    assert logged.payload["reason"] == stored


def test_the_feedback_form_caps_the_reason_and_the_route_clips_a_longer_post():
    import conftest
    from fastapi.testclient import TestClient

    from nest.repository import Repository
    from nest.web.app import app

    conftest.safe_unlink_db()
    with TestClient(app) as client:
        r = Repository()
        listing = _listing(r)
        page = client.get(f"/listings/{listing.id}")
        assert f'name="reason" maxlength="{feedback.REASON_MAX_CHARS}"' in page.text
        started = time.perf_counter()
        done = client.post(f"/listings/{listing.id}/feedback",
                           data={"kind": "reject", "reason": "rent " * 16000})
        assert done.status_code == 200
        assert time.perf_counter() - started < 10.0
        assert len(Repository().list_feedback(listing.id)[0].reason) <= feedback.REASON_MAX_CHARS
