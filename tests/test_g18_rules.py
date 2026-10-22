"""G18 S2 — the pure rule half of note evidence (``nest/enrichment/note_evidence.py``).

What is pinned here (evolution/G18-note-evidence.md §3.2\u2013§3.5, §3.14):

- the COMMITTED synthetic / paraphrased fixture ``tests/fixtures/note_synthetic.jsonl`` (D22): every
  polarity and false-friend case of §1.5 and of the "Yields nothing" column, so the zero-wrong-
  polarity gate runs on every machine, with or without the local gold set;
- the segmenter (no cut inside "1.5" / "$150.00", after an abbreviation, at a footnote star or a
  prose dash) and the matching normalisation;
- the source gates (manual notes, ``[from search]`` stubs, seed demos), the non-residential
  pre-gate and the other-unit gate (archive #157);
- typed coercion (a string ``"false"`` is never truthy), the LLM gates (verbatim snap, false
  friends, polarity, scope, boilerplate -> accepted / dissent / rejected) and every row of the
  §3.5 reconciler table;
- must-catch recall on the real dev texts W4013 / W4070 (read from a local, read-only copy of the
  working dataset; skipped with a clear message when no copy is on this machine);
- the Human's spot-check rulings (D25: a text floor that disagrees with the floor a <digits><letter>
  unit implies is a conflict; D26: several application-type fees are summed);
- the RULES_VERSION / PROMPT_VERSION digests.
"""
import ast
import json
import os
import sqlite3
import tempfile
from pathlib import Path

import pytest

from nest.enrichment import note_evidence as ne

FIXTURE = Path(__file__).parent / "fixtures" / "note_synthetic.jsonl"
CASES = [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines() if line.strip()]


# --------------------------------------------------------------------------- #
#  The synthetic fixture: every polarity / false-friend case                   #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_synthetic_fixture(case):
    r = ne.read_rules(case["text"], case["unit"])
    assert bool(r.skipped) == case["skipped"], r.skipped
    for target, want in case["expect"].items():
        got = r.results.get(target)
        if want is None:
            assert got is None, f"{target}: want silent, got {got}"
        elif want == "ABSTAIN":
            assert isinstance(got, ne.Abstained), f"{target}: want abstained, got {got}"
        else:
            assert isinstance(got, ne.Fact), f"{target}: want {want!r}, got {got}"
            assert ne._norm_value(got.value) == ne._norm_value(want), (target, got.value, want)
            assert type(got.value) is type(want) or isinstance(want, (int, float)) and \
                isinstance(got.value, (int, float)) and not isinstance(got.value, bool), \
                (target, type(got.value))
    shown = {d.target: d.value for d in r.display}
    for target, want in case["display"].items():
        assert shown.get(target) == want, (target, shown)
    for target, part in case["labels"].items():
        f = r.fact(target)
        assert f is not None and f.label and part in f.label, (target, f and f.label)
    for target, inferred in case["inferred"].items():
        f = r.fact(target)
        assert f is not None and f.inferred is inferred, (target, f and f.inferred)
    # Optional: what the rules-only reconciler decides (D25 lives there), as stored without an LLM.
    decided = ne.reconcile(r, None, "unavailable")
    for target, want in case.get("decide", {}).items():
        d = decided.get(target)
        if want is None:
            assert d is None or d.outcome == "none", f"{target}: want no value, got {d}"
        elif want == "CONFLICT":
            assert d is not None and d.outcome == "conflict" and d.value is None, (target, d)
        else:
            assert d is not None and d.outcome == "accept", (target, d)
            assert ne._norm_value(d.value) == ne._norm_value(want), (target, d.value, want)


def test_fixture_covers_every_named_case():
    """The §3.13 / task list of polarity and false-friend phrases all appear in the fixture."""
    blob = "\n".join(c["text"] for c in CASES).lower()
    for phrase in ("no elevator", "no laundry in building", "in unit 4b", "no washer/dryer",
                   "not rent stabilized", "1st floor commercial space", "second-floor lounge",
                   "2nd floor kitchen", "co-op", "food co-op", "co-brokers", "owner pays heat",
                   "no pet fees", "pet deposit (where applicable)", "(if applicable)",
                   "dishwasher cleaning tablets", "light rail", "light fixtures", "sunnyside",
                   "walk - down", "walk -in", "laundromat in building",
                   "laundry in building next door", "1.5 blocks away", "1.5 month's rent",
                   "$150.00", "pets allowed *upon approval only", "minutes to prospect park",
                   "commute", "path"):
        assert phrase in blob, phrase


def _invariants(text, reading):
    for res in reading.results.values():
        if isinstance(res, ne.Fact):
            assert res.quote and text[res.span[0]:res.span[1]] == res.quote
            assert res.span[0] <= res.cue[0] < res.cue[1] <= max(e for _, e in res.spans)
            for s, e in res.spans:
                assert text[s:e].strip()
            assert res.target in ne.TARGETS
        else:
            assert isinstance(res, ne.Abstained) and res.reason
            if res.span:
                assert text[res.span[0]:res.span[1]] == res.quote
    for f in reading.display:
        assert f.target in ne.DISPLAY_TARGETS and text[f.span[0]:f.span[1]] == f.quote


def test_every_quote_is_a_verbatim_span_of_the_text():
    """I2/I5: a fact's quote is the original text at its span (never the normalised copy)."""
    for c in CASES:
        _invariants(c["text"], ne.read_rules(c["text"], c["unit"]))
    text = "It\u2019s a \u201csunny\u201d 6th\u00a0floor walk\u2013up.\u200b No\u00a0elevator!"
    r = ne.read_rules(text)
    _invariants(text, r)
    assert r.fact("walkup_or_elevator").value == "walkup" and r.fact("floor").value == 6
    assert r.fact("good_light").quote.startswith("It\u2019s a \u201csunny\u201d")


def test_values_are_typed():
    r = ne.read_rules("NO BROKER FEE. $20 application fee. 6th floor walk up. Pet friendly. "
                      "One month security deposit. 7-minute walk to the E & F.")
    assert r.fact("tenant_broker_fee").value == 0.0 and isinstance(r.fact("tenant_broker_fee").value, float)
    assert r.fact("is_no_fee").value is True
    assert r.fact("application_fee").value == 20.0
    assert r.fact("floor").value == 6 and isinstance(r.fact("floor").value, int)
    assert r.fact("cat_friendly").value is True
    assert r.fact("security_deposit").value == {"months": 1.0}
    assert r.fact("subway_walk_min").value == 7


# --------------------------------------------------------------------------- #
#  Normalisation + segmenter                                                   #
# --------------------------------------------------------------------------- #
def test_normalise_for_matching_only():
    assert ne.normalize("It\u2019s \u201cSunny\u201d \u2013 a WALK - DOWN, walk -in closet") == \
        "it's \"sunny\" - a walk-down, walk-in closet"
    assert ne.normalize("a\u00a0b\u200bc\n\n d") == "a bc\nd"
    nt = ne.NormText("Walk\u2013Up  6th")
    assert nt.s == "walk-up 6th"
    a = nt.s.index("6th")
    assert nt.orig[slice(*nt.span(a, a + 3))] == "6th"


def _texts(text):
    segs = ne.segments(text)
    for s in segs:
        assert text[s.start:s.end] == s.text
    return [s.text for s in segs]


def test_segmenter_keeps_decimals_money_and_abbreviations_together():
    assert _texts("Laundry located 1.5 blocks away. No pets.") == \
        ["Laundry located 1.5 blocks away.", "No pets."]
    assert _texts("Application fee: $150.00 per applicant. Pet friendly.") == \
        ["Application fee: $150.00 per applicant.", "Pet friendly."]
    assert _texts("Approx. 500 sq. ft. with a dishwasher. Bright!") == \
        ["Approx. 500 sq. ft. with a dishwasher.", "Bright!"]
    assert _texts("Security Deposit: 1.5 Month's Rent") == ["Security Deposit: 1.5 Month's Rent"]


def test_segmenter_street_suffix_can_end_a_sentence():
    """Archive #236: '... Church Ave. Laundry right in the basement' is two sentences;
    'on St. Nicholas Avenue' is one."""
    assert _texts("Dining on Cortelyou Road and Church Ave. Laundry right in the basement.") == \
        ["Dining on Cortelyou Road and Church Ave.", "Laundry right in the basement."]
    assert _texts("Located on St. Nicholas Avenue near the park.") == \
        ["Located on St. Nicholas Avenue near the park."]


def test_segmenter_footnote_star_and_list_markers():
    assert _texts("Guarantors Accepted, Pets Allowed *upon approval only Showing by appointment") == \
        ["Guarantors Accepted, Pets Allowed *upon approval only Showing by appointment"]
    assert _texts("Apartment Features: * First-floor studio * Rear-facing apartment \u2013 not "
                  "street-facing * Quiet") == \
        ["Apartment Features:", "First-floor studio",
         "Rear-facing apartment \u2013 not street-facing", "Quiet"]
    assert _texts("Rental Details: - No elevator - Laundry in building -Dishwasher") == \
        ["Rental Details:", "No elevator", "Laundry in building", "Dishwasher"]
    # a prose dash is never a cut when no list is open
    assert _texts("Quiet Chelsea Studio \u2013 335 West 19th Street welcome home") == \
        ["Quiet Chelsea Studio \u2013 335 West 19th Street welcome home"]
    assert _texts("**NO BROKER FEE!!** **6th floor walk up. No elevator.** A massive 1-Bed.") == \
        ["NO BROKER FEE!!", "6th floor walk up.", "No elevator.", "A massive 1-Bed."]
    assert _texts("\u2022 Elevator \u2022 Laundry room | NO PETS\nHeat included") == \
        ["Elevator", "Laundry room", "NO PETS", "Heat included"]


def test_segment_heading_scopes_a_bare_washer_dryer():
    r = ne.read_rules("Building Amenities: \u2022 Washer/dryer \u2022 Gym")
    assert isinstance(r.results["laundry"], ne.Abstained)
    r = ne.read_rules("Apartment Features: \u2022 Washer/dryer \u2022 Dishwasher")
    assert r.fact("laundry").value == "in_unit"


def test_contiguous_supporting_segments_merge_into_one_quote():
    r = ne.read_rules("**6th floor walk up. No elevator.** Sunny.")
    assert r.fact("walkup_or_elevator").quote == "6th floor walk up. No elevator."
    assert r.fact("floor").quote == "6th floor walk up."


# --------------------------------------------------------------------------- #
#  Source and listing-level gates (§3.2)                                       #
# --------------------------------------------------------------------------- #
def test_source_excluded():
    assert ne.source_excluded("manual", "Sunny, cats ok") == "manual note"
    assert ne.source_excluded("streeteasy", "[from search] Upper West Side \u00b7 any \u00b7 $-4000") \
        == "search-card stub"
    assert ne.source_excluded("streeteasy", "Great price, but it's a 5th-floor walk-up with no laundry.") \
        == "seed demo"
    assert ne.source_excluded("streeteasy", "  ") == "no text"
    assert ne.source_excluded("streeteasy", "No elevator.") is None


def test_seed_notes_match_the_seed_demos():
    from nest.seed import sample_listings
    assert ne.SEED_NOTES == frozenset(l.notes for l in sample_listings())


def test_non_residential_pre_gate():
    q = ne.non_residential("Prime office space for lease. Ideal for your business. Elevator.")
    assert q == "Prime office space for lease."
    r = ne.read_rules("Prime office space for lease. Ideal for your business. Elevator.")
    assert r.skipped == 'non-residential: "Prime office space for lease."' and not r.results
    assert ne.non_residential("Warehouse district loft apartment, 2 bedrooms.") is None
    assert ne.non_residential("Ground floor retail space below; studio on the 3rd floor.") is None
    assert ne.non_residential("Home office space in the corner. Elevator building.") is None


def test_other_unit_gate():
    text = "STUDIO \u2013 Rent-Stabilized 1019 SOUTHERN BLVD #2E Bright studio. Bronx elevator building."
    assert ne.other_unit(text, "4e") == "#2E"
    assert ne.other_unit(text, "2E") is None
    assert ne.other_unit(text, None) is None and ne.other_unit(text, "~L1") is None
    assert ne.other_unit("Apt 3A is a 2nd-floor walk-up.", "3a") is None
    assert ne.other_unit("Apartment H is situated on the first floor.", "h") is None
    assert ne.other_unit("Apartment H is situated on the first floor.", "g") == "Apartment H"
    assert ne.other_unit("In unit W/D. Unit features: oak floors. 14 unit walk up.", "4b") is None
    assert ne.other_unit("Located in Building #2 of the complex.", "5c") is None
    r = ne.read_rules(text, "4e")
    assert r.other_unit == "#2E"
    assert isinstance(r.results["is_rent_stabilized"], ne.Abstained)
    assert "text describes unit #2E" in r.results["good_light"].reason
    assert r.fact("walkup_or_elevator").value == "elevator"      # building-scoped: stands
    r = ne.read_rules("Unit 7C has an in-unit washer and dryer. Laundry room too.", "4b")
    assert r.fact("laundry").value == "in_building"              # in_unit is unit-scoped


def test_boilerplate_sentences_are_not_read():
    r = ne.read_rules("We do not discriminate against people based on their source of income. "
                      "No pets.")
    assert r.fact("cat_friendly").value is False and "discriminate" not in r.fact("cat_friendly").quote


def test_stated_values_is_the_negation_aware_intake_reader():
    """§3.10: what the intake parsers use instead of substring checks."""
    assert ne.stated_values("No elevator. No laundry in building.") == \
        {"walkup_or_elevator": "walkup", "laundry": "none"}
    assert ne.stated_values("Open house in unit 4B.", unit="4b") == {}
    assert ne.stated_values("This apartment is not rent stabilized.") == {"is_rent_stabilized": False}
    assert ne.stated_values("1st floor commercial space; the apartment is on the third floor.") == \
        {"floor": 3}
    assert "cat_friendly" not in ne.stated_values("Pet friendly.")
    assert ne.stated_values("Pet friendly.", include_inferred=True) == {"cat_friendly": True}
    assert ne.stated_values("") == {}


# --------------------------------------------------------------------------- #
#  Typed coercion (§3.4 gate 6)                                                #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("target,raw,want", [
    ("cat_friendly", "false", False), ("cat_friendly", "False", False), ("cat_friendly", "true", True),
    ("cat_friendly", "yes", True), ("dishwasher", False, False), ("good_light", 1, True),
    ("is_rent_stabilized", 0, False),
    ("walkup_or_elevator", "walk-up", "walkup"), ("walkup_or_elevator", "Elevator", "elevator"),
    ("laundry", "in unit", "in_unit"), ("laundry", "in_building", "in_building"),
    ("laundry", "none", "none"),
    ("floor", "6", 6), ("floor", "6th", 6), ("floor", "sixth", 6), ("floor", 6.0, 6),
    ("subway_walk_min", "7", 7),
    ("tenant_broker_fee", "0", 0.0), ("tenant_broker_fee", "$1,250.00", 1250.0),
    ("tenant_broker_fee", "none", 0.0), ("application_fee", 20, 20.0),
    ("application_fee", "20.005", None),
    ("security_deposit", "1 month", {"months": 1.0}), ("security_deposit", "1.5 months", {"months": 1.5}),
    ("security_deposit", "one month", {"months": 1.0}), ("security_deposit", "$2,500", {"dollars": 2500.0}),
    ("security_deposit", "2500 dollars", {"dollars": 2500.0}),
    ("security_deposit", {"months": 2}, {"months": 2.0}),
    ("utilities_included", "heat, hot water", ["heat", "hot water"]),
    ("utilities_included", "all utilities", ["all utilities"]),
])
def test_coerce_accepts(target, raw, want):
    if want is None:
        with pytest.raises(ne.CoercionError):
            ne.coerce(target, raw)
        return
    got = ne.coerce(target, raw)
    assert got == want and type(got) is type(want)


@pytest.mark.parametrize("target,raw", [
    ("cat_friendly", "maybe"), ("cat_friendly", 2), ("cat_friendly", None), ("good_light", "1.0"),
    ("walkup_or_elevator", "attic"), ("laundry", "nearby"), ("laundry", 1),
    ("floor", True), ("floor", "0"), ("floor", 0), ("floor", "6.5"), ("floor", 6.5), ("floor", "-3"),
    ("floor", "top"), ("floor", 500), ("subway_walk_min", "45"), ("subway_walk_min", "a few"),
    ("application_fee", "-5"), ("application_fee", "nan"), ("application_fee", float("inf")),
    ("application_fee", "twenty"), ("application_fee", True), ("tenant_broker_fee", "15%"),
    ("security_deposit", "2500"), ("security_deposit", "13 months"), ("security_deposit", "$0"),
    ("security_deposit", {"months": 1, "dollars": 3}), ("utilities_included", ""),
    ("utilities_included", "parking"), ("other_move_in_fees", "x"), ("nope", "x"),
])
def test_coerce_rejects(target, raw):
    with pytest.raises(ne.CoercionError):
        ne.coerce(target, raw)


def test_a_false_string_never_reads_as_true():
    """The §3.4 type trap: bool('false') is True; coercion must not do that anywhere."""
    for target in ("cat_friendly", "good_light", "dishwasher", "is_rent_stabilized",
                   "has_bedroom_window", "ground_floor_busy_street"):
        assert ne.coerce(target, "false") is False
        assert ne.coerce(target, "FALSE ") is False


# --------------------------------------------------------------------------- #
#  The LLM half — schema, prompt, gates (§3.4)                                 #
# --------------------------------------------------------------------------- #
def test_schema_is_strict_and_matches_the_vocabulary():
    s = ne.EXTRACT_SCHEMA
    item = s["properties"]["facts"]["items"]
    assert s["additionalProperties"] is False and item["additionalProperties"] is False
    assert set(item["required"]) == set(item["properties"]) == {"target", "value", "scope", "quote"}
    assert item["properties"]["target"]["enum"] == list(ne.LLM_TARGETS)
    assert item["properties"]["scope"]["enum"] == list(ne.LLM_SCOPES)
    assert set(ne.LLM_TARGETS) <= set(ne.TARGETS) and set(ne.LLM_VOCAB) == set(ne.LLM_TARGETS)
    for t in ne.LLM_TARGETS:
        assert t in ne.SYSTEM_PROMPT, t
    assert ne.LLM_PURPOSE == "note_evidence"


def _gate(text, *facts, unit=None):
    raw = {"facts": [dict(zip(("target", "value", "scope", "quote"), f)) for f in facts]}
    return ne.gate_llm(text, raw, unit=unit)


def test_gate_snaps_a_one_word_bullet_to_its_segment():
    text = "Building amenities: \u2022 Elevator \u2022 Laundry room"
    [g] = _gate(text, ("walkup_or_elevator", "elevator", "building", "Elevator"))
    assert g.status == "accepted" and g.value == "elevator"
    assert text[g.span[0]:g.span[1]] == g.segment == "Elevator"


def test_gate_snaps_a_quote_spanning_two_segments():
    text = "**6th floor walk up. No elevator.** Sunny."
    places = ne.snap_quote(text, "6th floor walk up. No elevator.")
    [(segs, span, _)] = places
    assert len(segs) == 2 and text[span[0]:span[1]] == "6th floor walk up. No elevator."
    assert ne.snap_quote(text, "\u201csunny\u201d") and not ne.snap_quote(text, "sun")
    assert not ne.snap_quote(text, "walk up to the roof")


def test_gate_rejections_and_dissent():
    text = ("NO BROKER FEE!! 6th floor walk up. No elevator. Building Features: \u2022 Elevator "
            "Building (if applicable) \u2022 Laundry in building next door. Co-brokers welcome. "
            "Gym on the 2nd floor. In unit W/D is an available upgrade. Pet Information (if "
            "applicable) No pets. A sunny bedroom. Studio on the top floor.")
    out = _gate(text,
                ("walkup_or_elevator", "elevator", "building", "No elevator"),         # polarity
                ("walkup_or_elevator", "elevator", "building", "Elevator Building (if applicable)"),
                ("laundry", "in_building", "building", "Laundry in building next door"),
                ("laundry", "in_unit", "other_units_or_optional", "In unit W/D is an available upgrade"),
                ("laundry", "none", "nearby", "Laundry in building next door"),
                ("tenant_broker_fee", "0", "this_unit", "Co-brokers welcome"),        # false friend
                ("floor", "2", "this_unit", "Gym on the 2nd floor"),                  # amenity floor
                ("floor", "5", "this_unit", "6th floor walk up"),                     # polarity
                ("floor", "7", "this_unit", "Studio on the top floor"),               # not in quote
                ("cat_friendly", "false", "building", "No pets"),
                ("cat_friendly", "true", "this_unit", "No pets"),                     # negated
                ("is_rent_stabilized", "true", "building", "sunny"),                  # no mention
                ("has_bedroom_window", "true", "this_unit", "A sunny bedroom"),
                ("dishwasher", "true", "this_unit", "dishwasher"),                    # not in text
                ("good_light", "sunny", "this_unit", "sunny"),                        # coercion
                ("garage", "true", "this_unit", "x"),                                 # vocabulary
                ("tenant_broker_fee", "0", "this_unit", "NO BROKER FEE!!"))
    got = [(g.target, g.status) for g in out]
    assert got == [
        ("walkup_or_elevator", "dissent"), ("walkup_or_elevator", "rejected"),
        ("laundry", "dissent"), ("laundry", "dissent"), ("laundry", "accepted"),
        ("tenant_broker_fee", "rejected"), ("floor", "rejected"), ("floor", "dissent"),
        ("floor", "rejected"), ("cat_friendly", "accepted"), ("cat_friendly", "dissent"),
        ("is_rent_stabilized", "rejected"), ("has_bedroom_window", "accepted"),
        ("dishwasher", "rejected"), ("good_light", "rejected"), ("garage", "rejected"),
        ("tenant_broker_fee", "accepted"), ("is_no_fee", "accepted")]
    reasons = {(g.target, g.status, g.quote): g.reason for g in out}
    assert "polarity" in reasons[("walkup_or_elevator", "dissent", "No elevator")]
    assert "boilerplate" in reasons[("walkup_or_elevator", "rejected", "Elevator Building (if applicable)")]
    assert "false friend" in reasons[("tenant_broker_fee", "rejected", "Co-brokers welcome")]
    assert "room or amenity" in reasons[("floor", "rejected", "Gym on the 2nd floor")]
    assert "not written" in reasons[("floor", "rejected", "Studio on the top floor")]
    assert "does not mention" in reasons[("is_rent_stabilized", "rejected", "sunny")]
    bw = [g for g in out if g.target == "has_bedroom_window"][0]
    assert bw.inferred and bw.label


def test_gate_scope_rules():
    text = "Rent stabilized lease! Elevator building. Pet friendly. Dishwasher."
    st = {(g.target, g.scope): g.status for g in _gate(
        text,
        ("is_rent_stabilized", "true", "building", "Rent stabilized lease!"),
        ("is_rent_stabilized", "true", "this_unit", "Rent stabilized lease!"),
        ("walkup_or_elevator", "elevator", "building", "Elevator building."),
        ("walkup_or_elevator", "elevator", "nearby", "Elevator building."),
        ("cat_friendly", "true", "building", "Pet friendly."),
        ("dishwasher", "true", "building", "Dishwasher."))}
    assert st == {("is_rent_stabilized", "building"): "dissent",
                  ("is_rent_stabilized", "this_unit"): "accepted",
                  ("walkup_or_elevator", "building"): "accepted",
                  ("walkup_or_elevator", "nearby"): "dissent",
                  ("cat_friendly", "building"): "accepted",
                  ("dishwasher", "building"): "dissent"}


def test_gate_labels_inferred_pets_and_rejects_other_units_and_commercial():
    [g] = _gate("Small Pets Allowed (Breed Restrictions Apply) Subject to Landlord Approval",
                ("cat_friendly", "true", "building", "Small Pets Allowed"))
    assert g.status == "accepted" and g.inferred and "with landlord approval" in g.label
    [g] = _gate("STUDIO #2E. Bright studio.", ("good_light", "true", "this_unit", "Bright studio."),
                unit="4e")
    assert g.status == "rejected" and "#2E" in g.reason
    [g] = _gate("Office space for lease, ideal for your business. Elevator.",
                ("walkup_or_elevator", "elevator", "building", "Elevator"))
    assert g.status == "rejected" and "non-residential" in g.reason
    assert ne.gate_llm("No pets.", None) == [] and ne.gate_llm("No pets.", {"facts": "x"}) == []


def test_gate_top_floor_is_an_llm_only_floor():
    """§3.3 table: 'top floor of a four-story walk up' -> 4 comes from the LLM."""
    text = "This sunny 1BR apartment is located on the top floor of a four-story walk up building."
    assert ne.read_rules(text).fact("floor") is None
    [g] = _gate(text, ("floor", "4", "this_unit", "top floor of a four-story walk up building"))
    assert g.status == "accepted" and g.value == 4


# --------------------------------------------------------------------------- #
#  The reconciler (§3.5) — every row                                           #
# --------------------------------------------------------------------------- #
TEXT = "No elevator. Laundry room in the basement. Elevator Building (if applicable). Sunny studio."


def _llm(target, value, status="accepted", reason=None):
    return ne.LLMFact(target=target, raw_value=str(value), value=value, scope="building",
                      quote="q", status=status, reason=reason, span=(0, 1), segment="q")


def test_reconcile_rule_and_llm_agree():
    d = ne.reconcile(ne.read_rules(TEXT), [_llm("walkup_or_elevator", "walkup")], "read")
    w = d["walkup_or_elevator"]
    assert (w.outcome, w.value, w.method, w.badge) == ("accept", "walkup", "rule+llm", None)
    assert w.quote == "No elevator."


@pytest.mark.parametrize("status,badge", [("pending", "LLM pending"), ("unavailable", "LLM unavailable"),
                                          ("off", "LLM unavailable"), ("failed", "LLM failed")])
def test_reconcile_rule_with_llm_not_read(status, badge):
    d = ne.reconcile(ne.read_rules(TEXT), [_llm("walkup_or_elevator", "elevator")], status)
    w = d["walkup_or_elevator"]
    assert (w.outcome, w.value, w.method, w.badge) == ("accept", "walkup", "rule", badge)


def test_reconcile_rule_and_llm_found_nothing():
    d = ne.reconcile(ne.read_rules(TEXT), [], "read")
    assert (d["laundry"].outcome, d["laundry"].value, d["laundry"].method, d["laundry"].badge) == \
        ("accept", "in_building", "rule", "LLM found nothing")


def test_reconcile_rule_kept_over_a_non_polarity_rejection():
    rej = _llm("laundry", "in_unit", status="rejected", reason="quote not found verbatim in the text")
    d = ne.reconcile(ne.read_rules(TEXT), [rej], "read")["laundry"]
    assert (d.outcome, d.value, d.method, d.badge) == ("accept", "in_building", "rule", None)
    assert d.rejections == (rej,)


@pytest.mark.parametrize("llm", [
    _llm("walkup_or_elevator", "elevator"),
    _llm("walkup_or_elevator", "walkup", status="dissent", reason="scope: other units or optional"),
    _llm("walkup_or_elevator", "elevator", status="dissent", reason="polarity: the quote reads 'walkup'"),
])
def test_reconcile_disagreement_adopts_neither(llm):
    d = ne.reconcile(ne.read_rules(TEXT), [llm], "read")["walkup_or_elevator"]
    assert d.outcome == "conflict" and d.value is None and d.method is None
    assert d.rule_value == "walkup" and d.llm is llm
    assert d.conflict.startswith("rule read walkup, LLM read ")


def test_reconcile_rule_abstained_llm_read_is_a_conflict():
    rr = ne.read_rules("Elevator Building (if applicable)")
    assert isinstance(rr.results["walkup_or_elevator"], ne.Abstained)
    d = ne.reconcile(rr, [_llm("walkup_or_elevator", "elevator")], "read")["walkup_or_elevator"]
    assert d.outcome == "conflict" and d.value is None
    assert d.conflict.startswith("rule abstained (hedged: 'if applicable'), LLM read elevator")
    d = ne.reconcile(rr, [], "read")["walkup_or_elevator"]
    assert d.outcome == "none" and d.abstained


def test_reconcile_silent_rule_accepts_the_llm():
    d = ne.reconcile(ne.read_rules(TEXT), [_llm("dishwasher", True)], "read")["dishwasher"]
    assert (d.outcome, d.value, d.method, d.quote) == ("accept", True, "llm", "q")
    d = ne.reconcile(ne.read_rules(TEXT), [_llm("dishwasher", True)], "pending")
    assert "dishwasher" not in d


def test_reconcile_silent_rule_and_rejected_or_nothing():
    rej = _llm("dishwasher", True, status="rejected", reason="x")
    d = ne.reconcile(ne.read_rules(TEXT), [rej], "read")
    assert d["dishwasher"].outcome == "none" and d["dishwasher"].value is None
    assert "has_bedroom_window" not in d
    dis = _llm("dishwasher", True, status="dissent", reason="scope: nearby")
    assert ne.reconcile(ne.read_rules(TEXT), [dis], "read")["dishwasher"].outcome == "none"


def test_reconcile_llm_contradicting_itself_is_a_conflict():
    d = ne.reconcile(ne.read_rules(TEXT), [_llm("dishwasher", True), _llm("dishwasher", False)],
                     "read")["dishwasher"]
    assert d.outcome == "conflict" and d.value is None
    d = ne.reconcile(ne.read_rules(TEXT), [_llm("dishwasher", True),
                                           _llm("dishwasher", False, status="dissent", reason="r")],
                     "read")["dishwasher"]
    assert d.outcome == "conflict"


def test_reconcile_utilities_compare_included_items_and_fees_are_rules_only():
    rr = ne.read_rules("Heat and hot water included. $250 refundable move-in deposit.")
    d = ne.reconcile(rr, [_llm("utilities_included", ["hot water", "heat"])], "read")
    assert d["utilities_included"].method == "rule+llm"
    assert d["utilities_included"].value == "heat, hot water"
    d = ne.reconcile(rr, [_llm("utilities_included", ["heat"])], "read")
    assert d["utilities_included"].outcome == "conflict"
    assert d["other_move_in_fees"].method == "rule" and d["other_move_in_fees"].badge is None
    d = ne.reconcile(ne.read_rules(""), [_llm("utilities_included", ["gas"])], "read")
    assert d["utilities_included"].value == "gas" and \
        d["utilities_included"].detail == {"included": ["gas"], "excluded": [], "monthly_fee": None}


def test_reconcile_end_to_end_through_the_gates():
    text = "**NO BROKER FEE!!** **6th floor walk up. No elevator.** Laundry and pet friendly building."
    raw = {"facts": [
        {"target": "walkup_or_elevator", "value": "walkup", "scope": "building", "quote": "No elevator."},
        {"target": "floor", "value": "6", "scope": "this_unit", "quote": "6th floor walk up"},
        {"target": "tenant_broker_fee", "value": "0", "scope": "this_unit", "quote": "NO BROKER FEE!!"},
        {"target": "laundry", "value": "none", "scope": "nearby", "quote": "Laundry and pet friendly building"},
    ]}
    d = ne.reconcile(ne.read_rules(text, "93"), ne.gate_llm(text, raw, "93"), "read")
    assert d["walkup_or_elevator"].method == "rule+llm" and d["floor"].value == 6
    assert d["tenant_broker_fee"].method == d["is_no_fee"].method == "rule+llm"
    assert d["laundry"].outcome == "conflict"                    # rule in_building vs LLM dissent
    assert d["cat_friendly"].method == "rule" and d["cat_friendly"].badge == "LLM found nothing"
    with pytest.raises(ValueError):
        ne.reconcile(ne.read_rules(text), [], "maybe")


# --------------------------------------------------------------------------- #
#  The Human's spot-check rulings (2026-10-07): D25 and D26                     #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("unit, want", [
    ("3a", ("3A", 3)), ("3A", ("3A", 3)), ("12F", ("12F", 12)), ("#3-A", ("3A", 3)),
    ("93", None), ("406", None), ("1215", None), ("PHC", None), ("5RW", None), ("1AA", None),
    ("A9", None), ("L1", None), ("0A", None), ("~3a", None), ("", None), (None, None),
])
def test_d25_which_units_imply_a_floor(unit, want):
    """Only a <digits><letter> designator implies a floor; a purely numeric unit implies none."""
    assert ne.unit_floor(unit) == want


def test_d25_a_rule_floor_the_unit_disputes_is_a_conflict():
    text = "Apt 3A is a 2nd-floor walk-up alcove studio."
    r = ne.read_rules(text, "3a")
    assert r.fact("floor").value == 2 and r.unit_floor == ("3A", 3)       # the reading is kept
    for status in ("unavailable", "pending", "off", "failed"):
        d = ne.reconcile(r, None, status)
        assert d["floor"].outcome == "conflict" and d["floor"].value is None
        assert d["floor"].rule_value == 2 and d["floor"].quote == text and d["floor"].llm is None
        assert d["floor"].conflict == "the description says floor 2, but unit 3A implies floor 3"
        assert d["walkup_or_elevator"].outcome == "accept"                # only the floor is disputed
    msg = ne.conflict_message({"target": "floor", "kind": "reading", "reason": d["floor"].conflict})
    assert msg == ("The description is ambiguous about floor (the description says floor 2, but unit 3A "
                   "implies floor 3); neither reading was used.")
    plain = "A 2nd-floor walk-up alcove studio."
    for unit in ("2a", "93", None):
        assert ne.reconcile(ne.read_rules(plain, unit), None, "unavailable")["floor"].value == 2
    assert ne.reconcile(ne.read_rules(plain, "3a"), None, "unavailable")["floor"].outcome == "conflict"


def test_d25_the_llm_floor_is_disputed_too():
    """An LLM-only floor and a rule + LLM agreement are both checked against the unit."""
    text = "This sunny 1BR apartment is located on the top floor of a four-story walk up building."
    for unit, outcome in (("3A", "conflict"), ("4A", "accept"), ("406", "accept")):
        facts = _gate(text, ("floor", "4", "this_unit", "top floor of a four-story walk up building"),
                      unit=unit)
        d = ne.reconcile(ne.read_rules(text, unit), facts, "read")["floor"]
        assert d.outcome == outcome, unit
        if outcome == "conflict":
            assert d.llm.value == 4 and d.rule_value is None and "unit 3A implies floor 3" in d.conflict
        else:
            assert d.value == 4 and d.method == "llm"
    text = "Apt 3A is a 2nd-floor walk-up alcove studio."
    facts = _gate(text, ("floor", "2", "this_unit", "Apt 3A is a 2nd-floor walk-up alcove studio."), unit="3a")
    d = ne.reconcile(ne.read_rules(text, "3a"), facts, "read")["floor"]
    assert d.outcome == "conflict" and d.rule_value == 2 and d.llm.value == 2


def test_d25_intake_reader_drops_a_disputed_floor():
    assert "floor" not in ne.stated_values("Apt 3A is a 2nd-floor walk-up.", "3a")
    assert ne.stated_values("A 2nd-floor walk-up.", "2a")["floor"] == 2
    assert ne.stated_values("Apt 3A is a 2nd-floor walk-up.")["floor"] == 2


def test_d26_several_application_fees_are_summed_with_their_items():
    text = ("No Pets allowed. Coop Application fees: $200. Application Processing Fee, $20. "
            "Consumer/credit report, ($500. Move-in Coordination Deposit, $450. will be refunded)")
    f = ne.read_rules(text).fact("application_fee")
    assert f.value == 220.0 and f.label == ne.LABEL_APP_SUM == "sum of listed application fees"
    assert f.detail == {"items": [{"label": "coop application fee", "amount": 200.0},
                                  {"label": "application processing fee", "amount": 20.0}]}
    assert f.quote == "Coop Application fees: $200. Application Processing Fee, $20." and not f.inferred
    d = ne.reconcile(ne.read_rules(text), None, "unavailable")["application_fee"]
    assert d.outcome == "accept" and d.value == 220.0 and d.label == ne.LABEL_APP_SUM
    # A single fee keeps its own reading (no label, no items): "$20 credit check" is the fee.
    one = ne.read_rules("Fees: 1st month's rent, security deposit, and $20 credit check.").fact("application_fee")
    assert one.value == 20.0 and one.label is None and one.detail is None


# --------------------------------------------------------------------------- #
#  v3 (VERIFY V4-1 / V4-2): negation that does not sit right before the cue     #
# --------------------------------------------------------------------------- #
# Every phrasing the V4 review found read as its POSITIVE. The rules must give the stated "no"
# (or abstain); the rules-only decision (no key / LLM pending) must never store the positive,
# and the intake reader (paste / StreetEasy / capture) must not either.
V4_NEGATED = [
    ("The building does not have an elevator.", "walkup_or_elevator", "walkup"),
    ("This building doesn't have an elevator.", "walkup_or_elevator", "walkup"),
    ("Washer/dryer not permitted.", "laundry", None),
    ("Washer/dryer not allowed.", "laundry", None),
    ("Washers and dryers are not allowed in the apartment.", "laundry", None),
    ("Unfortunately the unit does not have laundry in the building.", "laundry", "none"),
    ("Laundry in building: No.", "laundry", "none"),
    ("Not pet friendly.", "cat_friendly", False),
    ("This unit is not pet friendly.", "cat_friendly", False),
    ("Pet friendly: No.", "cat_friendly", False),
    ("Not a walk-up.", "walkup_or_elevator", None),
    ("The apartment doesn't have a dishwasher.", "dishwasher", False),
    ("Dishwasher not included.", "dishwasher", False),
    ("The apartment does not get much natural light.", "good_light", False),
    ("Doesn't get a lot of light.", "good_light", False),
    ("Rent stabilized: No.", "is_rent_stabilized", False),
    ("This is not a no fee apartment.", "tenant_broker_fee", None),
    ("Bedroom window: none.", "has_bedroom_window", False),
    # the guard: negation forms the lexicon does not parse abstain instead of reading positive
    ("No access to an elevator.", "walkup_or_elevator", None),
    ("No dogs or cats allowed.", "cat_friendly", None),
    ("There is not really a dishwasher.", "dishwasher", None),
    ("It is not a bright apartment.", "good_light", None),
    ("Studio without a laundry room.", "laundry", None),
    ("It has never been rent stabilized.", "is_rent_stabilized", None),
    ("Dishwasher? No.", "dishwasher", None),
    ("Elevator? None.", "walkup_or_elevator", None),
]
_POSITIVE = {"walkup_or_elevator": "elevator", "laundry": ("in_unit", "in_building"),
             "cat_friendly": True, "dishwasher": True, "good_light": True, "is_rent_stabilized": True,
             "has_bedroom_window": True, "tenant_broker_fee": 0.0}


@pytest.mark.parametrize("text,target,want", V4_NEGATED, ids=[t for t, _, _ in V4_NEGATED])
def test_v3_negation_never_reads_the_positive(text, target, want):
    reading = ne.read_rules("Studio in Chelsea. " + text)
    got = reading.results.get(target)
    if want is None:
        assert isinstance(got, ne.Abstained), (target, got)
    else:
        assert isinstance(got, ne.Fact) and got.value == want and type(got.value) is type(want)
    decided = ne.reconcile(reading, None, "unavailable").get(target)
    pos = _POSITIVE[target]
    stored = decided.value if decided is not None and decided.outcome == "accept" else None
    assert stored not in (pos if isinstance(pos, tuple) else (pos,)), (text, stored)
    assert "is_no_fee" not in ne.stated_values(text) or ne.stated_values(text)["is_no_fee"] is not True
    from nest.sources import intake_reader
    intake = intake_reader.read_text(text)
    assert intake.get(target) not in (pos if isinstance(pos, tuple) else (pos,)), (text, intake)


def test_v3_not_a_no_fee_apartment_reads_as_a_fee_at_intake():
    """'This is not a no fee apartment' = a fee applies (no amount): intake sets is_no_fee False."""
    from nest.sources import intake_reader
    r = ne.read_rules("This is not a no fee apartment.")
    assert r.results["tenant_broker_fee"].reason == ne.FEE_APPLIES_REASON
    assert "is_no_fee" not in r.results
    assert intake_reader.read_text("This is not a no fee apartment.") == {"is_no_fee": False}
    assert ne.FEE_APPLIES_REASON.startswith(intake_reader.FEE_APPLIES)


def test_v3_guard_keeps_unrelated_negators_out():
    """'No fee' / 'non-smoking' / 'not only' / a negator in another clause do not void a cue."""
    for text, target, want in (
            ("No fee elevator building.", "walkup_or_elevator", "elevator"),
            ("Non-smoking pet friendly building.", "cat_friendly", True),
            ("No smoking, cats allowed.", "cat_friendly", True),
            ("Elevator building and no broker fee.", "walkup_or_elevator", "elevator"),
            ("No stairs to climb: elevator building.", "walkup_or_elevator", "elevator"),
            ("Not only bright but also quiet.", "good_light", True),
            ("No broker fee. Bright and sunny.", "good_light", True)):
        f = ne.read_rules(text).fact(target)
        assert f is not None and f.value == want, (text, f)


def test_v3_guard_abstains_with_the_negated_words():
    r = ne.read_rules("Fourth floor. No access to an elevator.")
    a = r.results["walkup_or_elevator"]
    assert isinstance(a, ne.Abstained) and a.reason == "negated: 'no access to an elevator'"
    assert a.quote == "No access to an elevator."


@pytest.mark.parametrize("text,target,value,quote", [
    ("Studio in Chelsea. Washers and dryers are not allowed in the apartment. Heat included.",
     "laundry", "in_unit", "Washers and dryers are not allowed in the apartment."),
    ("Studio in Chelsea. Washer/dryer not permitted. Heat included.",
     "laundry", "in_unit", "Washer/dryer not permitted."),
    ("Studio in Chelsea. The apartment never sees the sun. Heat included.",
     "good_light", "true", "The apartment never sees the sun."),
    ("Studio in Chelsea. Doesn't get a lot of light. Heat included.",
     "good_light", "true", "Doesn't get a lot of light."),
    ("Studio in Chelsea. The building does not have an elevator. Heat included.",
     "walkup_or_elevator", "elevator", "The building does not have an elevator."),
    ("Studio in Chelsea. Not pet friendly. Heat included.",
     "cat_friendly", "true", "Not pet friendly."),
])
def test_v3_gate_never_accepts_a_positive_from_a_negated_quote(text, target, value, quote):
    """V4-2: gate 3 sends an LLM positive quoting a negated sentence to dissent — with a rule
    reading of the opposite value, and also where the rules have no fact (abstained or silent)."""
    [g] = _gate(text, (target, value, "this_unit" if target != "walkup_or_elevator" else "building",
                       quote))
    assert g.status == "dissent" and g.reason.startswith("polarity"), g
    d = ne.reconcile(ne.read_rules(text), [g], "read").get(target)
    assert d is None or d.outcome != "accept" or d.value not in (True, "in_unit", "elevator"), d


def test_v3_gate_negator_check_stays_in_its_clause():
    """A negator in another clause or a 'no fee' does not void an LLM-only positive."""
    text = "Stabilized rent, no broker fee. Laundry nearby."
    [g] = _gate(text, ("is_rent_stabilized", "true", "this_unit", "Stabilized rent, no broker fee."))
    assert g.status == "accepted", g
    text = "The apartment sees the sun all day and no broker fee."
    [g] = _gate(text, ("good_light", "true", "this_unit", text))
    assert g.status == "accepted", g
    assert ne._negated_near("good_light", False, "no sun") is None      # only positives are checked


# --------------------------------------------------------------------------- #
#  v4 (VERIFY V6): the rehearsal's findings, paraphrased (D22)                 #
# --------------------------------------------------------------------------- #
# The rehearsal on copies with real LLM readings: all 6 LLM-only bedroom windows were inferred
# from the APARTMENT's light ("a bright one-bedroom"), a co-op move-in deposit was read as the
# security deposit, two subway minute counts both halves agreed on became disputes, and 3 of the
# 9 commercial ads were read.
def _raw(*facts):
    return {"facts": [dict(zip(("target", "value", "scope", "quote"), f)) for f in facts]}


def test_v4_an_llm_bedroom_window_is_adopted_only_as_a_confirmation():
    # LLM alone: rejected with the reason (kept for the panel), never a value
    text = "This bright and stylish one-bedroom offers an open floor plan filled with natural light."
    r = ne.read_rules(text)
    assert "has_bedroom_window" not in r.results                  # D24 needs a bedroom noun
    gated = ne.gate_llm(text, _raw(("has_bedroom_window", "true", "this_unit", text)))
    d = ne.reconcile(r, gated, "read")["has_bedroom_window"]
    assert d.outcome == "none" and d.value is None and d.method is None
    [rej] = d.rejections
    assert rej.status == "rejected" and rej.reason == ne.RULE_NEEDED_REASON
    assert ne.RULE_NEEDED_REASON == "a deal-breaker inference needs the rule reading"
    # a "no window" from the LLM alone is not adopted either
    d = ne.reconcile(ne.read_rules(TEXT), [_llm("has_bedroom_window", False)], "read")["has_bedroom_window"]
    assert d.outcome == "none" and [x.reason for x in d.rejections] == [ne.RULE_NEEDED_REASON]
    # the rules' own value, confirmed: rule+llm with the rule's D24 label
    text = "Quiet one-bedroom apartment. Relax in a sunny bedroom."
    gated = ne.gate_llm(text, _raw(("has_bedroom_window", "true", "this_unit", "Relax in a sunny bedroom.")))
    d = ne.reconcile(ne.read_rules(text), gated, "read")["has_bedroom_window"]
    assert (d.outcome, d.value, d.method, d.inferred) == ("accept", True, "rule+llm", True)
    assert d.label == "inferred from 'sunny bedroom'"
    # another value than the rules' stays a conflict (D1)
    text = "Note: windowless bedroom."
    gated = ne.gate_llm(text, _raw(("has_bedroom_window", "true", "this_unit", text)))
    assert ne.reconcile(ne.read_rules(text), gated, "read")["has_bedroom_window"].outcome == "conflict"
    # other targets keep §3.5's "silent rule + LLM -> accept, method llm"
    d = ne.reconcile(ne.read_rules(TEXT), [_llm("dishwasher", True)], "read")["dishwasher"]
    assert (d.outcome, d.method) == ("accept", "llm")


@pytest.mark.parametrize("text", [
    "This bright and stylish one-bedroom is filled with natural light.",
    "A massive, sunlit one-bedroom apartment near the park.",
    "Charming, sunny, fully renovated 1-bedroom on the ground floor.",
    "Sunny 1 bedroom apartment with great natural light.",
    "Spacious three-bedroom with lots of natural light.",
    "Renovated 4-bedroom with plenty of sun.",
    "Bright 2 bedroom, 1 bath with natural light throughout.",
    "Sunny bedroom apartment on a quiet block.",
])
def test_v4_d24_never_reads_the_unit_type_compound(text):
    assert ne.read_rules(text).results.get("has_bedroom_window") is None


@pytest.mark.parametrize("text,quote,value", [
    ("Co-op in Fort Lee. There is a $300 non-refundable board processing fee and a $250 refundable "
     "move-in deposit.", "There is a $300 non-refundable board processing fee and a $250 refundable "
     "move-in deposit.", "$250"),
    ("No Pets allowed. Consumer/credit report, ($500. Move-in Coordination Deposit, $450. will be "
     "refunded and $50. will be kept as an administrative Fee).",
     "($500. Move-in Coordination Deposit, $450. will be refunded", "$500"),
    ("A $300 pet deposit applies. Heat included.", "A $300 pet deposit applies.", "$300"),
    ("A holding deposit of $500 reserves the unit.", "A holding deposit of $500 reserves the unit.", "$500"),
    ("Key deposit: $100. Security deposit: $1,800.", "Key deposit: $100. Security deposit: $1,800.", "$100"),
])
def test_v4_an_llm_security_deposit_is_never_another_kind_of_deposit(text, quote, value):
    [g] = ne.gate_llm(text, _raw(("security_deposit", value, "this_unit", quote)))
    assert g.status == "rejected", g
    d = ne.reconcile(ne.read_rules(text), [g], "read").get("security_deposit")
    assert d is None or d.outcome != "accept" or d.value != g.value, d


def test_v4_a_security_deposit_beside_another_deposit_is_still_read():
    text = "Key deposit: $100. Security deposit: $1,800."
    assert ne.read_rules(text).fact("security_deposit").value == {"dollars": 1800.0}
    [g] = ne.gate_llm(text, _raw(("security_deposit", "$1,800", "this_unit", "Security deposit: $1,800.")))
    assert g.status == "accepted"
    d = ne.reconcile(ne.read_rules(text), [g], "read")["security_deposit"]
    assert (d.outcome, d.method) == ("accept", "rule+llm")
    text = "First month's rent and one month security deposit due at move-in."
    [g] = ne.gate_llm(text, _raw(("security_deposit", "1 month", "this_unit", text)))
    assert g.status == "accepted" and g.value == {"months": 1.0}


@pytest.mark.parametrize("text,quote,minutes", [
    ("Studio in Briarwood. Just a 7-minute walk to the Briarwood E & F subway station. Laundry on site.",
     "Just a 7-minute walk to the Briarwood E & F subway station.", 7),
    ("LAUNDRY IN THE BUILDING! 3 minutes to M/J/Z Myrtle Ave. Stores within 2 blocks.",
     "3 minutes to M/J/Z Myrtle Ave.", 3),
])
def test_v4_an_llm_subway_count_scoped_nearby_agrees_with_the_rules(text, quote, minutes):
    """A station is always 'nearby': the same minute count from both halves is rule+llm, not a
    dispute (archive #255, #438)."""
    r = ne.read_rules(text)
    assert r.fact("subway_walk_min").value == minutes
    [g] = ne.gate_llm(text, _raw(("subway_walk_min", str(minutes), "nearby", quote)))
    assert g.status == "accepted", g
    d = ne.reconcile(r, [g], "read")["subway_walk_min"]
    assert (d.outcome, d.value, d.method) == ("accept", minutes, "rule+llm")


def test_v4_a_different_nearby_subway_count_is_still_a_conflict():
    text = "A 7-minute walk to the E train. The F train is 9 minutes away."
    r = ne.read_rules(text)
    assert r.fact("subway_walk_min").value == 7
    [g] = ne.gate_llm(text, _raw(("subway_walk_min", "9", "nearby", "The F train is 9 minutes away.")))
    assert g.status == "accepted"
    assert ne.reconcile(r, [g], "read")["subway_walk_min"].outcome == "conflict"
    # "nearby" stays a dissent for the targets it never fits
    [g] = ne.gate_llm("Elevator building.", _raw(("walkup_or_elevator", "elevator", "nearby",
                                                  "Elevator building.")))
    assert g.status == "dissent" and g.reason == "scope: nearby"


# The 9 commercial ads of the archive (New Jersey offices, retail, a warehouse, a corner store).
ARCHIVE_COMMERCIAL = {192, 209, 296, 305, 313, 343, 354, 365, 434}


def test_v4_every_commercial_archive_ad_is_skipped_and_no_residential_one():
    path = _dev_db("archive.db")
    if path is None:
        pytest.skip("no local read-only copy of archive.db (set G18_DEV_DB_DIR); the committed "
                    "synthetic fixture still covers the gate")
    con = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT id, source, notes FROM listings").fetchall()
    finally:
        con.close()
    read = {lid: notes for lid, src, notes in rows if ne.source_excluded(src, notes) is None}
    skipped = {lid for lid, notes in read.items() if ne.non_residential(notes)}
    assert skipped == ARCHIVE_COMMERCIAL, (sorted(skipped - ARCHIVE_COMMERCIAL),
                                           sorted(ARCHIVE_COMMERCIAL - skipped))


@pytest.mark.parametrize("text,skipped", [
    ("Office-retail-professional space. Hardwood floors, central air.", True),
    ("Retail/office space on a busy avenue, 1,140 sq ft.", True),
    ("Prime commercial space, surrounded by shops and residential buildings.", True),
    ("Commercial space. Surrounded by a strong mix of residential and retail activity.", True),
    ("Residential unit above a retail space. Heat included.", False),
    ("Commercial space on the ground floor; the one-bedroom apartment is upstairs.", False),
    ("Quiet, residential block. Bright studio with a home office space.", False),
])
def test_v4_non_residential_gate(text, skipped):
    assert bool(ne.non_residential(text)) is skipped


# --------------------------------------------------------------------------- #
#  Versions (§3.14) and purity                                                 #
# --------------------------------------------------------------------------- #
# Changing the prompt, schema or LLM vocabulary changes this hash: bump PROMPT_VERSION and
# re-pin both together (a bump never re-reads anything automatically).
PROMPT_PIN = (1, "f02d61ed7bc2cd6d516bd0145a20427b7fea2df0e6e2d42e40b18f905a3067dc")
# Changing any rule OUTPUT on the synthetic fixture changes this hash: bump RULES_VERSION and
# re-pin both together (the one-time pass then re-runs and re-gates cached LLM output at $0).
# v2: D25, D26 and the codebook's "nearer station without minutes" (tests/test_g18_gold.py pins
# the outputs on the local dev + held-out texts too).
# v3: VERIFY V4-1/V4-2 negation forms + the polarity guard (47 cases added to the fixture; the
# 192 earlier cases read exactly as under v2).
# v4: VERIFY V6, the rehearsal's findings (20 cases added: bedroom-noun D24, other deposits,
# the non-residential gate; the 239 earlier cases read exactly as under v3).
# v5: "bedroom has a window" / "with windows" no longer read as NO window (12 parametrized cases);
# every fixture case reads exactly as under v4 (checked: the v5 digest with RULES_VERSION forced to 4
# equals the v4 pin).
RULES_PIN = (5, "4da943795b53018dcd9c70c0219457057be1f3910af88fc8e15424a061099181")


def test_prompt_version_pin():
    assert (ne.PROMPT_VERSION, ne.prompt_digest()) == PROMPT_PIN


def test_rules_version_pin():
    digest = ne.rules_digest([(c["text"], c["unit"]) for c in CASES])
    assert (ne.RULES_VERSION, digest) == RULES_PIN


def test_module_is_pure():
    """No database, network, settings or app import — stdlib only."""
    tree = ast.parse(Path(ne.__file__).read_text(encoding="utf-8"))
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree)
             if isinstance(n, ast.ImportFrom) and n.module and n.level == 0}
    assert not any(isinstance(n, ast.ImportFrom) and n.level for n in ast.walk(tree))
    assert mods <= {"__future__", "hashlib", "json", "math", "re", "dataclasses", "typing"}, mods


# --------------------------------------------------------------------------- #
#  Must-catch recall on the real dev texts (local copy only, D22)              #
# --------------------------------------------------------------------------- #
def _dev_db(name):
    """A read-only local copy of a dataset (never the live data/ directory): the
    G18_DEV_DB_DIR variable, the gitignored data_test/g18/, or a session scratch copy."""
    roots = []
    if os.environ.get("G18_DEV_DB_DIR"):
        roots.append(Path(os.environ["G18_DEV_DB_DIR"]))
    roots.append(Path(__file__).resolve().parent.parent / "data_test" / "g18")
    for root in roots:
        if (root / name).is_file():
            return root / name
    for p in sorted(Path(tempfile.gettempdir()).glob(f"claude/*/*/scratchpad/db2/{name}")):
        return p
    return None


def _notes(name, ids):
    path = _dev_db(name)
    if path is None:
        pytest.skip(f"no local read-only copy of {name} (set G18_DEV_DB_DIR); the committed "
                    f"synthetic fixture still covers every polarity case")
    con = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT l.id, l.source, l.notes, u.unit_number FROM listings l "
            "LEFT JOIN units u ON u.id = l.unit_id WHERE l.id IN (%s)" % ",".join("?" * len(ids)),
            list(ids)).fetchall()
    finally:
        con.close()
    return {r[0]: (r[1], r[2], r[3]) for r in rows}


def test_must_catch_w4013_and_w4070():
    rows = _notes("working.db", (4013, 4070))
    src, text, unit = rows[4013]
    assert ne.source_excluded(src, text) is None
    r = ne.read_rules(text, unit)
    assert r.fact("walkup_or_elevator").value == "walkup"
    assert "6th floor walk up. No elevator." in r.fact("walkup_or_elevator").quote
    assert r.fact("floor").value == 6
    assert r.fact("tenant_broker_fee").value == 0.0 and r.fact("is_no_fee").value is True
    cats = r.fact("cat_friendly")
    assert cats.value is True and cats.inferred and cats.label == "inferred from 'pet friendly'"
    src, text, unit = rows[4070]
    r = ne.read_rules(text, unit)
    assert r.fact("walkup_or_elevator").value == "walkup"
    assert r.fact("laundry").value == "none" and "1.5 blocks away" in r.fact("laundry").quote
    assert r.fact("cat_friendly").value is False
    assert r.fact("floor") is None                                # "Walk-up 2 flights" (§5.1)
    _invariants(text, r)


# The dev descriptions become regression pins (§3.13): the facts the rules read on each of the
# 13 working-copy descriptions (values only — the texts stay local).
DEV_PINS = {
    4001: {"application_fee": 20.0, "dishwasher": True, "laundry": "in_building",
           "walkup_or_elevator": "elevator"},
    4002: {"good_light": True, "has_bedroom_window": True, "walkup_or_elevator": "walkup"},
    4003: {"laundry": "in_unit"},
    4004: {"good_light": True, "laundry": "in_building", "walkup_or_elevator": "elevator"},
    4005: {"application_fee": 20.0, "walkup_or_elevator": "elevator"},
    4006: {"application_fee": 20.0, "cat_friendly": True, "dishwasher": True, "good_light": True,
           "laundry": "in_building", "security_deposit": {"months": 1.0},
           "utilities_included": "not included: electricity"},
    4011: {"good_light": True, "laundry": "in_building"},
    4013: {"application_fee": 20.0, "cat_friendly": True, "floor": 6, "good_light": True,
           "is_no_fee": True, "laundry": "in_building", "security_deposit": {"months": 1.0},
           "tenant_broker_fee": 0.0, "walkup_or_elevator": "walkup"},
    4040: {"floor": 1, "ground_floor_busy_street": False},
    4070: {"cat_friendly": False, "laundry": "none", "walkup_or_elevator": "walkup",
           "utilities_included": "not included: cooking gas, electricity, internet"},
    4071: {"cat_friendly": True, "floor": 2, "good_light": True, "walkup_or_elevator": "walkup"},
    4074: {"dishwasher": True},
    4080: {"application_fee": 20.0, "floor": 1, "good_light": True, "security_deposit": {"months": 1.0},
           "walkup_or_elevator": "walkup",
           "other_move_in_fees": [{"label": "Move-in fee ($275 per occupant)", "amount": None,
                                   "refundable": None}]},
}


# D25: the rules read these floors, but the listing's unit disputes them (4040 is unit 2A,
# "First-floor studio"; 4071 is unit 3A, "Apt 3A is a 2nd-floor walk-up") -> a conflict.
DEV_DISPUTED = {4040: ("floor",), 4071: ("floor",)}


def test_dev_regression_pins():
    rows = _notes("working.db", tuple(DEV_PINS))
    for lid, want in DEV_PINS.items():
        src, text, unit = rows[lid]
        r = ne.read_rules(text, unit)
        _invariants(text, r)
        got = {t: f.value for t, f in r.facts().items()}
        assert got == want, (lid, got)
        assert not [t for t, x in r.results.items() if isinstance(x, ne.Abstained)], lid
        decided = ne.reconcile(r, None, "unavailable")
        for t in want:
            outcome = "conflict" if t in DEV_DISPUTED.get(lid, ()) else "accept"
            assert decided[t].outcome == outcome, (lid, t, decided[t])


# Named archive hard cases (spec §1, wfout quantify) — never held-out listings.
ARCHIVE_PINS = {
    47: {"laundry": "in_building"},                     # in-unit W/D only an upgrade
    68: {"laundry": "in_building", "is_rent_stabilized": True, "walkup_or_elevator": "elevator"},
    71: {"laundry": "none"},                            # laundry in building next door
    157: {"walkup_or_elevator": "elevator"},            # the ad describes unit #2E
    205: {"security_deposit": {"months": 1.5}, "tenant_broker_fee": 0.0, "is_no_fee": True,
          "utilities_included": "heat, hot water"},
    227: {"cat_friendly": True, "security_deposit": {"months": 1.0}, "application_fee": 20.0},
    236: {"laundry": "in_building", "walkup_or_elevator": "elevator", "cat_friendly": True,
          "dishwasher": True, "good_light": True},
    240: {"walkup_or_elevator": "walkup", "floor": 3},
    294: {"security_deposit": {"months": 1.5}, "application_fee": 50.0, "floor": 3,
          "walkup_or_elevator": "walkup", "tenant_broker_fee": 0.0, "is_no_fee": True},
    405: {"laundry": "in_unit"},
    406: {"floor": 1, "subway_walk_min": 8, "is_rent_stabilized": True,
          "walkup_or_elevator": "elevator"},
    438: {"subway_walk_min": 3, "laundry": "in_building"},
}
ARCHIVE_SILENT = {47: ("tenant_broker_fee",), 54: ("dishwasher", "laundry", "cat_friendly"),
                  157: ("is_rent_stabilized", "good_light"), 236: ("tenant_broker_fee",),
                  240: ("cat_friendly",), 405: ("walkup_or_elevator", "floor"),
                  444: ("good_light",), 575: ("walkup_or_elevator",), 609: ("tenant_broker_fee",)}


def test_archive_hard_case_pins():
    ids = tuple(sorted(set(ARCHIVE_PINS) | set(ARCHIVE_SILENT)))
    rows = _notes("archive.db", ids)
    for lid in ids:
        src, text, unit = rows[lid]
        r = ne.read_rules(text, unit)
        _invariants(text, r)
        for t, v in ARCHIVE_PINS.get(lid, {}).items():
            f = r.fact(t)
            assert f is not None and ne._norm_value(f.value) == ne._norm_value(v), (lid, t, f)
        for t in ARCHIVE_SILENT.get(lid, ()):
            assert r.fact(t) is None, (lid, t, r.results.get(t))
    assert rows[157] and ne.read_rules(rows[157][1] and rows[157][1] or "", None) is not None
    r = ne.read_rules(rows[157][1], rows[157][2])
    assert r.other_unit == "#2E"
    r = ne.read_rules(rows[405][1], rows[405][2])
    assert any(d.target == "below_grade" for d in r.display)


# v5: a stated window is never read as no window (it triggered the no_bedroom_window deal-breaker)
@pytest.mark.parametrize("text", [
    "Bedroom has a window.", "Bedroom with windows and deep closet.", "Each bedroom has windows.",
    "The bedroom has a large window.", "Bedroom with window.", "Bedrooms with windows facing the park."])
def test_v5_a_stated_bedroom_window_is_never_read_as_none(text):
    f = ne.read_rules(text).results.get("has_bedroom_window")
    assert f is None or f.value is not False, (text, f and f.rule)


@pytest.mark.parametrize("text", [
    "Windowless bedroom.", "Bedroom without a window.", "The bedroom has no windows.",
    "Bedroom with no window.", "The bedroom does not have a window.", "Bedroom window: none."])
def test_v5_a_stated_missing_bedroom_window_still_reads_none(text):
    f = ne.read_rules(text).results.get("has_bedroom_window")
    assert f is not None and f.value is False, (text, f and f.rule)

