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
"""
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
    "elevator": ["elevator", "lift"],
    "laundry": ["laundry", "washer", "dryer", "w/d"],
    "dishwasher": ["dishwasher"],
    "natural_light": ["light", "sunny", "sunlight", "bright", "windows"],
    "cat_friendly": ["cat", "cats", "pet", "pets"],
    "near_subway": ["subway", "train", "station", "commute"],
    "rent_stabilized": ["rent-stabilized", "rent stabilized", "stabilized"],
    "no_broker_fee": ["broker", "fee", "no-fee"],
    "within_budget": ["budget", "price", "expensive", "cheap", "afford", "rent"],
    "high_walkup": ["walk-up", "walkup", "stairs"],
    "no_bedroom_window": ["window", "windowless"],
    "ground_floor_busy_street": ["ground floor", "busy street"],
}


def test_every_seeded_preference_has_an_explicit_keyword_list():
    assert {p.key for p in SEEDED} == set(feedback._SEEDED_TERMS) == set(KEYWORDS)


@pytest.mark.parametrize("key,word", [(k, w) for k, words in KEYWORDS.items() for w in words])
def test_each_seeded_preference_is_matched_by_its_keywords(key, word):
    assert _mentions(f"honestly the {word} decided it") == {key}
    assert _mentions(f"{word.upper()}!") == {key}                 # case-insensitive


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
