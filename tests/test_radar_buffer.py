import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

import httpx

import radar_buffer as rb

NOW = datetime(2026, 12, 21, 0, 6, tzinfo=rb.BJT)
DAY = "2026-12-21"
HIT = ["CCA1501", "A333", "B-1234", "780000"]
VRS = SimpleNamespace(lookup={"CCA1501": ("PEK", "SHA"), "SIA100": ("SIN", "PVG"),
                              "BAW100": ("LHR", "JFK")}.get)
CN = {"PEK", "SHA", "PVG"}


def test_midnight_and_idempotent_replay(tmp_path):
    records = {}
    samples = [(NOW.timestamp(), [HIT, HIT], "adsb_fi"), (NOW.timestamp() - 600, [HIT], "adsb_lol")]
    assert rb.replay(samples, tmp_path, DAY, records, VRS, CN, {})["buffer_added"] == 2
    assert rb.replay(samples, tmp_path, DAY, records, VRS, CN, {})["buffer_added"] == 0
    old = json.loads((tmp_path / "2026-12-20.json").read_bytes())
    assert old[0]["source"] == "adsb_lol"
    assert records["CA1501|PEK"]["source"] == "adsb_fi"
    assert old[0]["captured_at"].endswith("23:56:00+08:00")
    assert records["CA1501|PEK"]["flight_date"] == DAY


def test_cache_alone_can_only_add_a_sighting(tmp_path):
    records = {}
    no_route = SimpleNamespace(lookup=lambda cs: None)
    cache = {"CCA1501": dict(origin="PEK", destination="SHA", found=True)}
    samples = [(NOW.timestamp(), [HIT], "adsb_lol")]
    stats = rb.replay(samples, tmp_path, DAY, records, no_route, CN, cache)
    assert stats["buffer_added"] == 1 and stats["buffer_routes_filled"] == 0
    row = records["CA1501|"]
    assert row["status"] == "route_pending" and not row["destination"]
    assert row["registration"] == "B-1234"
    assert rb.replay(samples, tmp_path, DAY, records, no_route, CN, cache)["buffer_added"] == 0


def test_airport_filter_and_sources(tmp_path):
    items = [HIT, ["SIA100", *HIT[1:]], ["BAW100", *HIT[1:]], ["CES544", *HIT[1:]],
             ["CCA1502", "UNKNOWN", "", ""], None]
    records = {}
    rb.replay([(NOW.timestamp(), items, "adsb_lol")], tmp_path, DAY, records, VRS, CN, {})
    assert len(records) == 2
    rows = list(records.values())
    assert rb.automatic_counts(rows + [dict(rows[0], source="manual_import"),
                                        dict(rows[0], source="demo"), dict(rows[0], actual_aircraft="UNKNOWN")],
                               CN) == {"mainland_auto_today": 2, "domestic_auto_today": 1}
    assert rb.automatic_counts(rows, set()) == {}


def test_preserve_existing_and_fill_missing_route(tmp_path):
    old = dict(callsign="CCA1501", source="adsb_fi", actual_aircraft="A359")
    records = {"CA1501|": old}
    stats = rb.replay([(NOW.timestamp(), [HIT], "adsb_fi")], tmp_path, DAY, records, VRS, CN, {})
    assert stats == {"buffer_added": 0, "buffer_routes_filled": 1}
    assert records == {"CA1501|PEK": dict(old, origin="PEK", destination="SHA")}


def test_partial_buffer_outage(monkeypatch):
    hour = int(NOW.timestamp() // 3600)
    def respond(req):
        h = int(req.url.path[1:])
        if h == hour:
            return httpx.Response(503)
        return httpx.Response(200, json={"samples": [
            {"at": (h * 3600 + i * 240) * 1000, "rows": [HIT]} for i in range(15)]})
    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(rb.httpx, "AsyncClient", lambda **kw: client)
    samples, status = asyncio.run(rb.download(NOW, {}))
    assert status["buffer_failed_hours"] == 1
    assert len(status["buffer_complete_hours"]) == 23
    assert len(samples) == 358


def test_western_grid_gaps_and_timed_only_fallback():
    from backend.flight_legs import distance

    base = rb.EXTRA_POINTS + [p[:2] for k, zone in rb.RADAR_ZONES.items() if k.startswith("cn_")
                              for p in zone["points"]]
    # BPX, YUS, GOQ and two gaps along long-distance routes.
    for point in [(30.55, 97.11), (32.84, 97.04), (36.4, 94.78), (38.7, 91.6), (42.3, 104.8)]:
        assert min(distance(point, q) for q in base) > 250 * 1.852
        assert min(distance(point, q) for q in rb.WESTERN_POINTS) < 250 * 1.852

    received, stats = [], {}
    live = dict(callsign="TBA9868", aircraft_icao="A319", registration="B-1234",
                hex="780000", alt_baro=20000, ground_speed=300, seen_sec=1)

    async def lookup(lat, lon, dist, timeout):
        assert dist == 250
        if (lat, lon) == rb.WESTERN_POINTS[0]:
            return [live, dict(live, seen_sec=120)]
        if (lat, lon) == rb.WESTERN_POINTS[-1]:
            raise httpx.ReadTimeout("offline")
        return []

    def on_fix(item):
        received.append(item)
        return True

    result = asyncio.run(rb.regional_recheck(SimpleNamespace(lookup_by_point_fi_only=lookup),
                                              SimpleNamespace(enrich_aircraft=lambda ac: ac),
                                              ["cn_east"], on_fix=on_fix, stats=stats))
    assert received == [live] and not result
    assert stats == dict(western_points_attempted=4, western_points_with_fixes=1)


def test_regional_recheck_filters_ground_and_stale_observations():
    live = dict(callsign="CCA1501", aircraft_icao="A333", registration="B-1234", hex="780000",
                alt_baro=20000, ground_speed=300, seen_sec=1)
    visited = []

    async def lookup(lat, lon, dist, timeout):
        visited.append((lat, lon))
        if len(visited) == 2:
            raise httpx.ReadTimeout("offline")
        if len(visited) == 1:
            return [live, dict(live, alt_baro="ground"), dict(live, seen_sec=300)]
        return []

    checks = asyncio.run(rb.regional_recheck(SimpleNamespace(lookup_by_point_fi_only=lookup),
                                              SimpleNamespace(enrich_aircraft=lambda ac: ac), ["cn_east"]))
    assert len(visited) == len(rb.EXTRA_POINTS) + 1 + len(rb.WESTERN_POINTS)
    assert visited[-4:] == rb.WESTERN_POINTS
    assert len(checks) == 1
    assert checks[0][1:] == ([HIT], "adsb_fi")
