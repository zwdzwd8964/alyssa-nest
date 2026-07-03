"""G5 — offline subway-graph commute heuristic (pure, no DB/network).

Pins the honesty properties: every number is labelled with a source and carries an
I5 derivation; it is monotonic in distance; a line change adds the transfer penalty;
and a point with no station in walking range falls to a labelled 'rough' floor —
never a bare or fabricated number."""
from nest.domain import subway_graph as sg

TIMES_SQ = (40.7557, -73.9870)   # 1/2/3/7/N/Q/R/W/S
ST_72 = (40.7784, -73.9819)      # 1/2/3  (shares a line with Times Sq)
BEDFORD = (40.7171, -73.9569)    # L only (no line shared with Times Sq)
ATLANTIC = (40.6844, -73.9766)   # farther south
FAR_NJ = (40.55, -74.35)         # no NYC station within walking range


def test_no_coords_is_labelled_never_a_bare_number():
    r = sg.estimate(None, ST_72)
    assert r["minutes"] is None and r["source"] == "none"
    r2 = sg.estimate(TIMES_SQ, None)
    assert r2["minutes"] is None and r2["source"] == "none"


def test_near_stations_gives_labelled_subway_estimate_with_derivation():
    r = sg.estimate(TIMES_SQ, ST_72)
    assert r["source"] == "subway_graph"
    assert isinstance(r["minutes"], int) and r["minutes"] > 0
    assert "walk" in r["detail"] and "train" in r["detail"]   # the I5 derivation


def test_monotonic_in_distance():
    near = sg.estimate(TIMES_SQ, ST_72)["minutes"]
    far = sg.estimate(TIMES_SQ, ATLANTIC)["minutes"]
    assert far > near


def test_transfer_penalty_when_no_shared_line():
    same_line = sg.estimate(TIMES_SQ, ST_72)          # shares 1/2/3
    cross_line = sg.estimate(TIMES_SQ, BEDFORD)        # Times Sq (no L) -> Bedford (L only)
    assert "train" in same_line["detail"]
    assert "transfer" in cross_line["detail"]          # the penalty is applied + explained


def test_rough_floor_when_no_nearby_station():
    r = sg.estimate(TIMES_SQ, FAR_NJ)
    assert r["source"] == "rough"
    assert isinstance(r["minutes"], int) and "rough" in r["detail"]
