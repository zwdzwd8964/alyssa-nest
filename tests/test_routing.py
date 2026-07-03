"""G5 — routing/geocoding adapter: the I3 logging floor + the I1 location-only
payload + graceful degrade. These are the live privacy gates under North Star v1.4."""
from nest.sources import _http, routing


def test_available_requires_key():
    assert routing.get_provider({}).name == "null"
    assert routing.get_provider({"secret_gmaps_routing_key": "k"}).name == "google"


def test_payload_is_location_only():
    # The whitelist builders accept ONLY coords / an address — a Listing can't be passed.
    p = routing.build_matrix_params((40.75, -73.99), [(40.71, -74.0)], "transit", 123)
    assert set(p) <= {"origins", "destinations", "mode", "units", "departure_time"}
    assert "key" not in p
    g = routing.build_geocode_params("31-00 47th Ave, Astoria")
    assert set(g) == {"address"}


def test_matrix_logs_every_call_and_parses_minutes(monkeypatch, repo):
    fake = {"rows": [{"elements": [
        {"status": "OK", "duration": {"value": 1680}},   # 28 min
        {"status": "OK", "duration": {"value": 2100}},   # 35 min
    ]}]}
    monkeypatch.setattr(_http, "get_json", lambda url, headers=None, timeout=12: fake)
    prov = routing.GoogleRoutingProvider({"secret_gmaps_routing_key": "k"})
    mins = prov.matrix(repo, (40.75, -73.99), [(1, (40.71, -74.0)), (2, (40.70, -73.95))])
    assert mins == [28, 35]
    logs = [d for d in repo.list_decisions() if d.event_type == "outbound_geo"]
    assert len(logs) == 1 and logs[0].payload["destinations_count"] == 2


def test_call_logged_even_when_network_fails(monkeypatch, repo):
    def boom(url, headers=None, timeout=12):
        raise OSError("network down")
    monkeypatch.setattr(_http, "get_json", boom)
    prov = routing.GoogleRoutingProvider({"secret_gmaps_routing_key": "k"})
    mins = prov.matrix(repo, (40.75, -73.99), [(1, (40.71, -74.0))])
    assert mins == [None]                                       # graceful — no crash
    logs = [d for d in repo.list_decisions() if d.event_type == "outbound_geo"]
    assert len(logs) == 1                                       # the attempt was still logged (send-time)


def test_key_never_in_the_decision_log(monkeypatch, repo):
    monkeypatch.setattr(_http, "get_json", lambda url, headers=None, timeout=12: {"rows": []})
    prov = routing.GoogleRoutingProvider({"secret_gmaps_routing_key": "SUPERSECRET"})
    prov.matrix(repo, (40.75, -73.99), [(1, (40.71, -74.0))])
    for d in repo.list_decisions():
        assert "SUPERSECRET" not in (d.summary + str(d.payload))
