"""G18 S5 — the subway walk estimated from map coordinates (§3.7, D10).

The vendored NY Open Data "MTA Subway Stations" table is pinned (row count, checksum, header, no
Staten Island Railway rows); the nearest-station search is a pure haversine with deterministic
ties; the estimate reuses the G15.3 walk rule and honours both guards (1 mile; known outside the
five boroughs). The ship gate — median |MTA estimate - StreetEasy estimate| <= 1 minute — runs on
a read-only local copy of the datasets when one is present, and is skipped otherwise.

Pure tests: no network; the dataset copies are opened read-only.
"""
import hashlib
import json
import math
import os
import sqlite3
import statistics
import tempfile
from pathlib import Path

import pytest

from nest import data_foundation as df
from nest.enrichment import mta

DOT = chr(0xB7)
RAW_SHA256 = "98e2d387a7576ff43c685e2e1210e66979efb00ce0f0d18b5567496fbadb72c9"
TABLE_SHA256 = "0ac63638dbda4eb25233678a5ec7f284abf708667b1431e860f9980b4254bb90"
TABLE_ROWS = 475

TIMES_SQ = (40.75529, -73.987495)          # stop 127, Times Sq-42 St (1 2 3)
DITMARS = (40.775036, -73.912034)          # stop R01, Astoria-Ditmars Blvd (N W)


# --------------------------------------------------------------------------- #
#  The vendored table                                                         #
# --------------------------------------------------------------------------- #
def _data_lines():
    text = mta.TABLE_PATH.read_text(encoding="utf-8")
    return [ln for ln in text.splitlines() if ln and not ln.startswith("#")]


def test_vendored_table_is_pinned():
    assert mta.table_checksum() == TABLE_SHA256
    lines = _data_lines()
    assert lines[0] == ",".join(mta.COLUMNS)
    assert len(lines) - 1 == TABLE_ROWS
    assert len(mta.load_stations()) == TABLE_ROWS


def test_vendored_header_records_source_date_rows_licence_and_raw_checksum():
    header = [ln for ln in mta.TABLE_PATH.read_text(encoding="utf-8").splitlines()
              if ln.startswith("#")]
    text = "\n".join(header)
    assert "# source: https://data.ny.gov/resource/39hk-dx4f.csv" in header
    assert "# retrieved: 2026-10-07" in header
    assert f"# rows: {TABLE_ROWS} (496 downloaded; 21 Staten Island Railway rows" in text
    assert "# licence: NY State Open Data terms of use" in header
    assert f"# raw sha256: {RAW_SHA256}" in header


def test_no_staten_island_railway_and_unique_stop_ids():
    stations = mta.load_stations()
    assert {s.borough for s in stations} == {"M", "Bk", "Q", "Bx"}
    ids = [s.stop_id for s in stations]
    assert len(ids) == len(set(ids))
    assert all(s.routes and s.name for s in stations)


@pytest.mark.parametrize("stop_id,name,routes,lat,lng", [
    ("R01", "Astoria-Ditmars Blvd", ("N", "W"), 40.775036, -73.912034),
    ("127", "Times Sq-42 St", ("1", "2", "3"), 40.75529, -73.987495),
    ("631", "Grand Central-42 St", ("4", "5", "6"), 40.751776, -73.976848),
    ("D43", "Coney Island-Stillwell Av", ("D", "F", "N", "Q"), 40.577422, -73.981233),
])
def test_known_stations(stop_id, name, routes, lat, lng):
    by_id = {s.stop_id: s for s in mta.load_stations()}
    s = by_id[stop_id]
    assert (s.name, s.routes, s.lat, s.lng) == (name, routes, lat, lng)
    near = mta.nearest_station(lat, lng)
    assert near["distance_feet"] == 0 and near["station"] == name


# --------------------------------------------------------------------------- #
#  The loader and the nearest-station search                                  #
# --------------------------------------------------------------------------- #
def _table(tmp_path, rows, comments=("# a comment", "  # an indented comment")):
    p = tmp_path / "stations.csv"
    body = list(comments) + [",".join(mta.COLUMNS)] + [",".join(r) for r in rows]
    p.write_text("\n".join(body) + "\n", encoding="utf-8")
    return p


def test_loader_skips_comment_lines_and_unusable_rows(tmp_path):
    p = _table(tmp_path, [
        ("A1", "1", "Alpha", "M", "A C", "40.70", "-73.99"),
        ("B1", "2", "Bad lat", "M", "B", "", "-73.99"),
        ("", "3", "No id", "M", "C", "40.70", "-73.98"),
        ("C1", "4", "Gamma", "Bk", "G", "40.71", "-73.95"),
    ])
    stations = mta.load_stations(p)
    assert [s.stop_id for s in stations] == ["A1", "C1"]
    assert stations[0].routes == ("A", "C")


def test_haversine_one_degree_of_latitude():
    feet = mta.distance_feet(40.0, -74.0, 41.0, -74.0)
    assert abs(feet - 6371000.0 * math.pi / 180 / 0.3048) < 1e-6 * feet
    assert mta.distance_feet(*TIMES_SQ, *TIMES_SQ) == 0


def test_ties_break_on_stop_id_whatever_the_row_order():
    a = mta.Station("Z9", "1", "East", "M", ("E",), 40.0, -73.999)
    b = mta.Station("A1", "2", "West", "M", ("W",), 40.0, -74.001)
    for table in ((a, b), (b, a)):
        assert mta.nearest_station(40.0, -74.0, table)["station"] == "West"


def test_lines_join_the_station_complex_nearest_stop_first():
    near = mta.nearest_station(*TIMES_SQ)
    assert near["station"] == "Times Sq-42 St" and near["stop_id"] == "127"
    lines = near["lines"].split(", ")
    assert lines[:3] == ["1", "2", "3"]
    assert {"7", "A", "C", "E", "N", "Q", "R", "W", "S"} <= set(lines)
    assert len(lines) == len(set(lines))
    assert mta.nearest_station(*DITMARS)["lines"] == "N, W"


@pytest.mark.parametrize("lat,lng", [
    (None, -73.98), (40.75, None), ("", -73.98), (True, -73.98), (40.75, False),
    (float("nan"), -73.98), (float("inf"), -73.98), (91, -73.98), (40.75, -181), ("north", "west"),
])
def test_unusable_coordinates_give_nothing(lat, lng):
    assert mta.nearest_station(lat, lng) is None
    assert mta.estimate(lat, lng, True) is None


def test_numeric_strings_are_coordinates():
    assert mta.nearest_station(str(TIMES_SQ[0]), str(TIMES_SQ[1]))["stop_id"] == "127"


# --------------------------------------------------------------------------- #
#  The estimate and its guards                                                #
# --------------------------------------------------------------------------- #
def test_estimate_reuses_the_g15_3_walk_rule_and_labels_itself():
    lat, lng = 40.7580, -73.9855                        # a block from Times Square
    near = mta.nearest_station(lat, lng)
    est = mta.estimate(lat, lng, True)
    assert est["subway_walk_min"] == df.walk_minutes(near["distance_feet"])
    assert (est["nearest_subway"], est["subway_lines"], est["distance_feet"]) == \
        (near["station"], near["lines"], near["distance_feet"])
    assert est["label"] == f"est. from map distance {DOT} {near['station']}"
    prov = est["provenance"]
    walk = prov["subway_walk_min"]
    assert walk["from"] == mta.SOURCE == "mta_stations"
    assert walk["rule"] == df.WALK_RULE and walk["estimate"] is True
    assert walk["value"] == est["subway_walk_min"] and walk["label"] == est["label"]
    assert walk["distance_feet"] == near["distance_feet"] and walk["stop_id"] == near["stop_id"]
    assert prov["nearest_subway"]["value"] == near["station"]
    assert prov["subway_lines"]["value"] == near["lines"]
    assert "estimate" not in prov["nearest_subway"]      # the station itself is not an estimate


def test_walk_rule_boundaries_through_the_estimate(monkeypatch):
    for feet, minutes in ((0, 0), (264, 2), (2112, 10), (2113, 11), (5280, 25)):
        monkeypatch.setattr(mta, "nearest_station", lambda *a, _f=feet: {
            "station": "X", "lines": "A", "distance_feet": _f, "stop_id": "X1",
            "complex_id": "1", "borough": "M"})
        assert mta.estimate(40.75, -73.98, True)["subway_walk_min"] == minutes


def test_one_mile_guard_is_inclusive(monkeypatch):
    def at(feet):
        monkeypatch.setattr(mta, "nearest_station", lambda *a: {
            "station": "X", "lines": "A", "distance_feet": feet, "stop_id": "X1",
            "complex_id": "1", "borough": "M"})
        return mta.estimate(40.75, -73.98, None)
    assert mta.MAX_FEET == 5280
    assert at(5280)["subway_walk_min"] == 25
    assert at(5281) is None


def test_one_mile_guard_on_real_geometry():
    one_mile_deg = 5280 * 0.3048 / 6371000.0 * 180 / math.pi
    lat, lng = DITMARS
    table = [s for s in mta.load_stations() if s.stop_id == "R01"]
    assert mta.estimate(lat + 0.95 * one_mile_deg, lng, True, table) is not None
    assert mta.estimate(lat + 1.05 * one_mile_deg, lng, True, table) is None


def test_borough_guard_known_outside_nyc_gets_nothing():
    assert mta.estimate(*TIMES_SQ, False) is None
    assert mta.estimate(*TIMES_SQ, True)["nearest_subway"] == "Times Sq-42 St"
    assert mta.estimate(*TIMES_SQ, None)["nearest_subway"] == "Times Sq-42 St"   # unknown: 1 mile decides


def test_estimate_for_uses_the_d21_locality_test():
    assert mta.estimate_for(*TIMES_SQ, neighborhood="McGinley Square") is None          # Jersey City
    assert mta.estimate_for(
        *TIMES_SQ, url="https://streeteasy.com/building/1208-50-street-north_bergen/1") is None
    assert mta.estimate_for(*TIMES_SQ, neighborhood="East Harlem") is not None
    assert mta.estimate_for(*TIMES_SQ) is not None                                       # unknown


@pytest.mark.parametrize("name,lat,lng", [
    ("Hoboken waterfront", 40.7372, -74.0277),
    ("Exchange Place, Jersey City", 40.7163, -74.0328),
    ("Newport, Jersey City", 40.7270, -74.0340),
    ("Port Imperial, Weehawken", 40.7765, -74.0130),
])
def test_new_jersey_waterfront_is_beyond_a_mile_even_with_unknown_locality(name, lat, lng):
    assert mta.estimate(lat, lng, None) is None, name


def test_module_is_offline_and_pure():
    src = Path(mta.__file__).read_text(encoding="utf-8")
    for banned in ("sqlite3", "urllib", "requests", "httpx", "openai", "socket"):
        assert f"import {banned}" not in src


# --------------------------------------------------------------------------- #
#  Re-vendoring                                                               #
# --------------------------------------------------------------------------- #
RAW_HEADER = ('"gtfs_stop_id","station_id","complex_id","division","line","stop_name","borough",'
              '"cbd","daytime_routes","structure","gtfs_latitude","gtfs_longitude"')


def test_build_table_drops_sir_and_records_the_raw_checksum(tmp_path):
    raw = tmp_path / "raw.csv"
    raw.write_text("\n".join([
        RAW_HEADER,
        '"R01","1","1","BMT","Astoria","Astoria-Ditmars Blvd","Q","false","N W","Elevated",'
        '"40.775036","-73.912034"',
        '"S09","500","500","SIR","Staten Island","Tottenville","SI","false","SIR","At Grade",'
        '"40.512764","-74.251961"',
    ]) + "\n", encoding="utf-8")
    out = tmp_path / "mta_stations.csv"
    assert mta.build_table(raw, out, retrieved="2026-10-07") == 1
    text = out.read_text(encoding="utf-8")
    assert f"# raw sha256: {hashlib.sha256(raw.read_bytes()).hexdigest()}" in text
    assert "# rows: 1 (2 downloaded; 1 Staten Island Railway rows" in text
    assert b"\r\n" not in out.read_bytes()
    stations = mta.load_stations(out)
    assert [(s.stop_id, s.name, s.routes) for s in stations] == [("R01", "Astoria-Ditmars Blvd", ("N", "W"))]


def test_build_table_refuses_a_download_missing_a_column(tmp_path):
    raw = tmp_path / "raw.csv"
    raw.write_text('"gtfs_stop_id","stop_name"\n"R01","Astoria"\n', encoding="utf-8")
    with pytest.raises(ValueError):
        mta.build_table(raw, tmp_path / "out.csv")


def test_checksum_ignores_crlf_checkouts(tmp_path):
    lf = tmp_path / "lf.csv"
    crlf = tmp_path / "crlf.csv"
    lf.write_bytes(b"# x\na,b\n1,2\n")
    crlf.write_bytes(b"# x\r\na,b\r\n1,2\r\n")
    assert mta.table_checksum(lf) == mta.table_checksum(crlf)


# --------------------------------------------------------------------------- #
#  The ship gate (§3.7): median |MTA - StreetEasy| <= 1 minute                #
# --------------------------------------------------------------------------- #
def _dev_db(name):
    """A read-only local copy of a dataset (never the live data/ directory)."""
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


def _pairs(path):
    """(MTA minutes, StreetEasy minutes) for listings with coordinates (own, else the linked
    building's, following merged_into) AND a StreetEasy transit row with a distance."""
    con = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        out = []
        for row in con.execute("SELECT unit_id, attributes FROM listings ORDER BY id").fetchall():
            attrs = json.loads(row["attributes"] or "{}")
            lat, lng = attrs.get("lat"), attrs.get("lng")
            if row["unit_id"] is None:
                continue
            uid = df.resolve_merged(con, "units", row["unit_id"])
            unit = con.execute("SELECT building_id FROM units WHERE id = ?", (uid,)).fetchone()
            if unit is None:
                continue
            bid = df.resolve_merged(con, "buildings", unit["building_id"])
            if lat is None or lng is None:
                b = con.execute("SELECT lat, lng FROM buildings WHERE id = ?", (bid,)).fetchone()
                lat, lng = (b["lat"], b["lng"]) if b is not None else (None, None)
            se = con.execute("SELECT distance_feet FROM transit_proximity WHERE building_id = ? "
                             "AND distance_feet IS NOT NULL ORDER BY distance_feet LIMIT 1",
                             (bid,)).fetchone()
            near = mta.nearest_station(lat, lng)
            if se is None or near is None:
                continue
            out.append((df.walk_minutes(near["distance_feet"]), df.walk_minutes(se["distance_feet"])))
        return out
    finally:
        con.close()


@pytest.mark.parametrize("name,min_pairs", [("working.db", 8), ("archive.db", 100)])
def test_ship_gate_median_within_one_minute_of_streeteasy(name, min_pairs):
    path = _dev_db(name)
    if path is None:
        pytest.skip(f"no local read-only copy of {name} (set G18_DEV_DB_DIR)")
    pairs = _pairs(path)
    assert len(pairs) >= min_pairs
    assert statistics.median(abs(m - s) for m, s in pairs) <= 1
