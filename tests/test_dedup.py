"""G4 Track A — deduplication honesty core (pure functions, no DB).

These pin the guarantees the whole dedup tournament was judged on: a missing unit
number can never authorize a fold, a conflicting known field blocks a fold, the
union never overwrites a known value with an unknown, and the mandatory adversarial
case (two different units, same building, identical rent, no unit number) FLAGS
rather than silently folding.
"""
from nest.domain import dedup
from nest.models import Listing


def L(**kw):
    return Listing(**kw)


# --- normalization ------------------------------------------------------------
def test_normalized_building_preserves_queens_house_number_hyphen():
    # A Queens house number (19-24) must NOT be collapsed to a unit separator.
    assert dedup.normalized_building("19-24 22nd Road, Astoria #2A") == "19-24 22nd road astoria"
    # Two different Queens grid buildings stay DISTINCT (the over-fold bug guard).
    assert dedup.normalized_building("26-41 3rd Street") != dedup.normalized_building("26-45 3rd Street")


def test_normalized_building_canonicalizes_and_strips_unit():
    a = dedup.normalized_building("212 W 91st St #836")
    b = dedup.normalized_building("212 West 91st Street, Apt 1139")
    assert a == "212 west 91st street" == b     # same building, unit stripped, canonicalized


def test_unit_token():
    assert dedup.unit_token(L(address="212 West 91st Street #836")) == "836"
    assert dedup.unit_token(L(address="5 Ave A, Apt 3B")) == "3b"
    assert dedup.unit_token(L(address="207 39th Street")) is None   # UNKNOWN, not a blank match


def test_signature_buckets_same_building_together():
    s1, _ = dedup.dup_signature(L(address="212 W 91st St #836", bedrooms=0))
    s2, _ = dedup.dup_signature(L(address="212 West 91st Street #1139", bedrooms=0))
    assert s1 == s2


# --- confidence ---------------------------------------------------------------
def test_high_confidence_needs_positive_unit_match():
    a = L(id=1, address="417 Gregory Ave #2", bedrooms=1, rent=1650)
    b = L(id=2, address="417 Gregory Ave #2", bedrooms=1, rent=1650)
    level, reasons, conflict = dedup.dup_confidence(a, b)
    assert level == "high" and conflict is False


def test_different_units_block_fold():
    a = L(id=1, address="212 West 91st Street #836", bedrooms=0, rent=3000)
    b = L(id=2, address="212 West 91st Street #1139", bedrooms=0, rent=3000)
    level, reasons, conflict = dedup.dup_confidence(a, b)
    assert level == "low" and conflict is True      # distinct apartments


def test_known_field_conflict_blocks_fold():
    # Same building + unit, but one is no-fee and one has a fee -> shown, not merged.
    a = L(id=1, address="10 Main St #4", bedrooms=1, rent=3000, is_no_fee=True)
    b = L(id=2, address="10 Main St #4", bedrooms=1, rent=3000, is_no_fee=False)
    level, reasons, conflict = dedup.dup_confidence(a, b)
    assert conflict is True and level != "high"


def test_ADVERSARIAL_case_same_building_same_rent_no_unit_flags_not_folds():
    # Two DIFFERENT studios, same building, identical rent, NO unit number.
    a = L(id=293, address="207 39th Street", neighborhood="Sunset Park", bedrooms=0, rent=2000)
    b = L(id=299, address="207 39th Street", neighborhood="Sunset Park", bedrooms=0, rent=2000)
    level, reasons, conflict = dedup.dup_confidence(a, b)
    assert level == "medium"          # a FLAG, never HIGH
    assert level != "high"            # the load-bearing guarantee: no silent fold
    assert "unit number missing" in " ".join(reasons).lower()


def test_geo_cogate_rejects_far_apart_same_address():
    # Same normalized building string + same unit + same rent, but coordinates in
    # two different boroughs -> geo co-gate demotes from HIGH (borough-agnostic edge).
    a = L(id=1, address="100 Broadway #5", bedrooms=1, rent=3000,
          attributes={"lat": 40.71, "lng": -74.01, "unit": "5"})
    b = L(id=2, address="100 Broadway #5", bedrooms=1, rent=3000,
          attributes={"lat": 40.65, "lng": -73.95, "unit": "5"})   # ~8 km away
    level, _, _ = dedup.dup_confidence(a, b)
    assert level != "high"


# --- cluster ------------------------------------------------------------------
def test_cluster_folds_true_dup_flags_adversarial():
    listings = [
        L(id=300, address="417 Gregory Ave #2", bedrooms=1, rent=1650),
        L(id=301, address="417 Gregory Ave #2", bedrooms=1, rent=1650),
        L(id=293, address="207 39th Street", bedrooms=0, rent=2000),
        L(id=299, address="207 39th Street", bedrooms=0, rent=2000),
    ]
    res = dedup.cluster(listings)
    assert [300, 301] in res["folds"]                          # true dup folds
    sug_pairs = {frozenset((a, b)) for a, b, *_ in res["suggestions"]}
    assert frozenset((293, 299)) in sug_pairs                  # adversarial pair only flagged
    assert not any(293 in f or 299 in f for f in res["folds"])  # never folded


def test_cluster_respects_dismissed_pairs():
    listings = [
        L(id=1, address="417 Gregory Ave #2", bedrooms=1, rent=1650),
        L(id=2, address="417 Gregory Ave #2", bedrooms=1, rent=1650),
    ]
    res = dedup.cluster(listings, dismissed_pairs=[frozenset((1, 2))])
    assert res["folds"] == [] and res["suggestions"] == []     # a dismissed pair is never re-suggested


# --- union_view ---------------------------------------------------------------
def test_union_lifts_known_never_overwrites_with_unknown():
    a = L(id=1, is_no_fee=True, security_deposit=2000, tenant_broker_fee=None)
    b = L(id=2, is_no_fee=None, security_deposit=None, tenant_broker_fee=0.0)
    fields, conflicts = dedup.union_view([a, b])
    assert fields["is_no_fee"] is True          # A's known value survives B's unknown
    assert fields["security_deposit"] == 2000
    assert fields["tenant_broker_fee"] == 0.0   # filled from B where A was unknown
    assert conflicts == []


def test_union_records_conflict_shows_both():
    a = L(id=1, rent=3000)
    b = L(id=2, rent=3090)   # within a fold's tight band, but a distinct known value
    fields, conflicts = dedup.union_view([a, b])
    assert any(c["field"] == "rent" and set(c["values"]) == {3000, 3090} for c in conflicts)
