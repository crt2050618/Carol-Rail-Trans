"""Airborne matches must not invent landings, stops or marketing flight numbers."""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

import global_feed as g
from backend.aviation_ref import (REGIONAL_TYPES, flight_identity, flight_no_to_callsign,
                                  get_aircraft_info, get_airline_info, normalize_aircraft_code)
from backend.services.providers import (
    AdsbLolProvider, CHINA_FLEET_TYPE_BATCHES, CLOUD_FLEET_TYPE_BATCHES, VrsBulkRouteIndex,
)
from backend.services.cloud_git import merge_rows, refresh_status, save_rows

NOW = datetime(2026, 12, 29, 0, 25, tzinfo=timezone(timedelta(hours=8)))
TAR = {"A123AB": ("N123AB", "E145")}
FIX = dict(hex="A123AB", callsign="PDT0123", registration="N123AB", aircraft_icao="E145",
           lat=0., lon=1., track=90., alt_baro=14000, ground_speed=300.,
           seen_sec=2, seen_pos=3, source="adsb_lol", snapshot_time=NOW.timestamp()+4)


@pytest.fixture
def index(tmp_path):
    ref = VrsBulkRouteIndex(cache_dir=tmp_path)
    ref.positions = {"AAA": (0., 0., 25.), "BBB": (0., 2., 100.)}
    ref.routes = {"PDT0123": ("AAA", "BBB")}
    return ref


def match(index, planes=(FIX,), today=(), yesterday=(), mainland=frozenset({"CTU"}), tar=TAR):
    return g.supplement(planes, today, yesterday, index, mainland, tar, NOW)


def test_airborne_only_and_idempotent(index):
    rows, stats = match(index)
    assert stats == dict(checked=1, matched=1, added=1, regional=1, overnight=0)
    row, = rows
    assert (row["flight_no"], row["callsign"], row["airline_iata"]) == ("PT123", "PDT0123", "PT")
    assert (row["origin"], row["destination"], row["registration"]) == ("AAA", "BBB", "N123AB")
    assert row["status"] == "observed" and row["source"] == "adsb_lol"
    assert row["capture_method"] == "global" and "lat" not in row and "arr_time_actual" not in row
    assert row["captured_at"] == "2026-12-29T00:25:04+08:00"
    assert not match(index, today=rows)[0]
    for source in ("manual_import", "airline_3u", "adsb_lol"):
        existing = dict(flight_no="PT0123", origin="CCC", source=source, status="route_pending")
        assert not match(index, today=[existing])[0]
        assert existing["origin"] == "CCC" and existing["status"] == "route_pending"
    other = dict(row, captured_at=(NOW-timedelta(hours=1)).isoformat())
    assert match(index, yesterday=[other])[1]["overnight"] == 1
    assert match(index, yesterday=[dict(other, captured_at=(NOW-timedelta(days=1)).isoformat())])[0]
    assert match(index, yesterday=[dict(other, origin="CCC")])[0]


def test_zero_padding_is_only_a_live_lead_and_never_a_route_lookup(index):
    index.routes = {"PDT123": ("AAA", "BBB")}
    assert index.lookup("PDT0123") is None
    rows, _ = match(index)
    row, = rows
    assert (row["flight_no"], row["callsign"], row["route_evidence"]) == ("PT123", "PDT0123", "padded_callsign")
    assert index.lookup("PDT0123") is None
    assert not match(index, tar={})[0]
    assert not match(index, planes=[dict(FIX, track=270.)])[0]
    assert not match(index, planes=[dict(FIX, seen_pos=91)])[0]
    assert not match(index, planes=[dict(FIX, callsign="PDT0123A")])[0]
    assert not match(index, mainland={"AAA", "BBB"})[0]
    assert not match(index, yesterday=[dict(row, captured_at=(NOW-timedelta(hours=1)).isoformat())])[0]
    unknown = dict(row, flight_no="PT0123", origin="", destination="", status="route_pending")
    assert match(index, today=[unknown])[0] == rows
    assert not match(index, today=[unknown, dict(unknown, flight_no="PT555")])[0]
    prior = dict(row, callsign="PDT123", captured_at=(NOW-timedelta(hours=1)).isoformat())
    assert not match(index, yesterday=[prior, dict(row, registration="N11111")])[0]
    assert g.observation_call("PDT0123A") != g.observation_call("PDT123A")
    for change in (dict(origin="AAA"), dict(registration="N99999"), dict(source="manual_import"),
                   dict(flight_date="2026-12-27"), dict(icao_hex="000000")):
        assert not match(index, today=[dict(unknown, **change)])[0]
    assert unknown["origin"] == ""


def test_zero_padding_refuses_ambiguous_or_impossible_aircraft(index):
    index.routes = {"PDT1": ("AAA", "BBB"), "PDT001": ("BBB", "AAA")}
    assert not g.unpadded_route("PDT01", index, "E145")
    index.routes["PDT001"] = ()
    assert not g.unpadded_route("PDT01", index, "E145")
    index.routes["PDT001"] = ("AAA", "CCC", "BBB")
    assert not g.unpadded_route("PDT01", index, "E145")
    index.routes.pop("PDT001")
    assert g.unpadded_route("PDT01", index, "E145") == ("AAA", "BBB")
    index.positions["BBB"] = (0., 100., 50.)
    assert not g.unpadded_route("PDT01", index, "AT76")
    assert not g.unpadded_route("PDT01", index, "DH8C")
    assert not g.unpadded_route("PDT01", index, "E145")
    assert g.unpadded_route("PDT01", index, "B789") == ("AAA", "BBB")


def test_reissued_airframe_is_checked_before_speed_filter(index):
    index.routes["ACA439"] = ("AAA", "BBB")
    plane = dict(FIX, hex="C01407", callsign="ACA439", registration="C-FHPE",
                 aircraft_icao="DH3T", ground_speed=395, alt_baro=19000)
    hit = {"C01407": ("C-FHPE", "DH3T")}
    rows, _ = match(index, [plane], tar=hit)
    assert [(r["actual_aircraft"], r["reported_aircraft"]) for r in rows] == [("BCS3", "DH3T")]
    assert not match(index, [plane], tar={"C01407": ("C-FHPD", "DH3T")})[0]


def test_ambiguous_calls_signals_and_references(index):
    for different in ({"hex": "A124AB", "registration": "N124AB"},
                      {"callsign": "PDT124", "registration": "N124AB"},
                      {"callsign": "PDT124", "hex": "A124AB"}):
        assert not match(index, planes=[FIX, dict(FIX, **different)])[0]
    assert not match(index, mainland={"AAA"})[0]
    assert not match(index, mainland=set())[0]
    assert not match(index, tar={})[0]
    assert not match(index, tar={"A123AB": ("N123AB", "E135")})[0]
    assert not match(index, tar={"A123AB": ("N999XY", "E145")})[0]
    for route in ((), ("AAA", "AAA"), ("AAA", "CCC", "BBB"), ("AAA", "ZZZ")):
        index.routes["PDT0123"] = route
        assert not match(index)[0]


def test_global_merge_recounts_without_hiding_provenance(index, tmp_path):
    row, = match(index)[0]
    other = dict(row, registration="N500XY", icao_hex="A555AB", captured_at=NOW.isoformat())
    merged, = merge_rows([other], [row])
    assert merged["prior_observations"] == [other]
    folder = tmp_path / "flights"
    folder.mkdir()
    pending = dict(row, flight_no="PT125", status="route_pending")
    save_rows(folder/"2026-12-29.json", [merged, pending])
    refresh_status(folder, [{"global_feed": {"added": 0, "today": 10}}])
    status = json.loads((tmp_path / "latest_status.json").read_bytes())
    assert status["global_feed"] == dict(added=0, today=1, routes_today=1, regional_today=1)


@pytest.mark.parametrize("change", [
    {"track": 270}, {"track": float("nan")}, {"lat": 2.4}, {"lon": 2.3},
    {"lat": None}, {"ground_speed": 50.}, {"alt_baro": "ground"}, {"alt_baro": None},
    {"seen_sec": 160}, {"seen_pos": 55}, {"seen_pos": None}, {"snapshot_time": None},
    {"snapshot_time": NOW.timestamp()-3600}, {"registration": "UNKNOWN"}, {"hex": "FFFFFF"},
    {"aircraft_icao": "UNKNOWN"}, {"source": "demo"}, {"hex": "781234"}, {"registration": "B-1234"},
])
def test_bad_fix_cannot_create_leg(index, change):
    assert not match(index, planes=[dict(FIX, **change)], tar={"unused": None})[0]


def test_cache_requires_a_live_fix_and_same_direction(index, tmp_path, monkeypatch):
    from backend import config
    from backend.services.providers import _live_route
    route = {"origin": "AAA", "destination": "BBB", "callsign": "PDT0123"}
    assert g.verified_fallback(FIX, route, index.positions) == route
    for change in (dict(track=270.), dict(seen_pos=70), dict(lat=None),
                   dict(aircraft_icao="C208", ground_speed=410.)):
        assert not g.verified_fallback(dict(FIX, **change), route, index.positions)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    assert not _live_route(FIX, route)
    ap = tmp_path / "vrs_cache" / "airports.csv"
    ap.parent.mkdir()
    ap.write_text("ICAO,IATA,Latitude,Longitude,AltitudeFeet\nKAAA,AAA,0,0,25\nKBBB,BBB,0,2,100\n")
    assert _live_route(FIX, route) == route
    assert not _live_route(FIX, dict(route, callsign="PDT0124"))
    assert not _live_route(FIX, dict(route, destination="DDD"))


def test_short_route_and_dateline():
    a, b = (0., 179.65, 1300.), (0., -179.65, 890.)
    assert g.on_route(dict(FIX, lon=-180., alt_baro=3500), a, b)
    assert not g.on_route(dict(FIX, lon=-180., alt_baro=1050), a, b)
    assert not g.on_route(dict(FIX, lon=-180.), b, a)


def test_commuter_operating_callsigns_and_implausible_legs(index):
    assert flight_no_to_callsign("GF110") == "GFA110"
    assert get_airline_info("GBA")["name_en"] == "Barrier Air"
    assert flight_identity("OGN364") == "OG364"
    assert flight_identity("JSX123") == "XE123"
    assert flight_identity("QLK1278") == "QLK1278"
    ac = dict(FIX, callsign="GBA110", aircraft_icao="C208", registration="ZK-SDD", ground_speed=140)
    index.routes["GBA110"] = ("AAA", "BBB")
    row, = match(index, planes=[ac], tar={"unused": None})[0]
    assert row["flight_no"] == "GBA110" and row["airline_name"] == "Barrier Air"
    assert not match(index, planes=[dict(ac, alt_baro=35000)], tar={"unused": None})[0]
    index.positions["BBB"] = (0., 20., 0.)
    assert not match(index, planes=[dict(ac, aircraft_icao="DHC6", lon=10.)], tar={"unused": None})[0]


def test_regional_operators_models_and_suffixes():
    for call, code in dict(PDT="PT", ENY="MQ", RPA="YX", SKW="OO", EDV="9E", QXE="QX", JIA="OH").items():
        assert g.operator(call + "123") == code
        assert flight_identity(call + "0123") == code + "123"
    assert g.operator("EIN9WM") == "EI" and flight_identity("EIN9WM") == "EIN9WM"
    for bad in ("", "PDT", "PDT000", "PDT01234", "FDX123", "UPS15", "N123AB"):
        assert not g.operator(bad)
    for title, code in (("DHC-6", "DHC6"), ("Y-12", "Y12"), ("Y-12F", "Y12F"),
                        ("CRJ1000", "CRJX"), ("ERJ-145", "E145"), ("CRJ100", "CRJ1")):
        assert normalize_aircraft_code(title) == code and code in REGIONAL_TYPES
        assert not get_aircraft_info(code)["is_widebody"]
    assert get_aircraft_info("A306")["is_widebody"]
    assert get_aircraft_info("A310")["is_widebody"]


def test_small_commuter_needs_matching_registry_and_direct_route(index):
    ac = dict(FIX, callsign="KAP1854", aircraft_icao="P212", alt_baro=7000, ground_speed=147)
    index.routes["KAP1854"] = ("AAA", "BBB")
    known = {"A123AB": ("N123AB", "P212")}
    row, = match(index, planes=[ac], tar=known)[0]
    assert (row["flight_no"], row["registration"]) == ("9K1854", "N123AB")
    assert not match(index, planes=[ac], tar={"unrelated": None})[0]
    assert not match(index, planes=[ac], tar=TAR)[0]
    index.routes["KAP1854"] = ("AAA", "BBB", "AAA")
    assert not match(index, planes=[ac], tar=known)[0]


def test_cloud_reuses_type_batches_and_stops_on_429(monkeypatch):
    assert len(CLOUD_FLEET_TYPE_BATCHES) == 3
    types = sum(CLOUD_FLEET_TYPE_BATCHES, [])
    assert len(set(types)) == len(types) and REGIONAL_TYPES <= set(types)
    assert set(sum(CHINA_FLEET_TYPE_BATCHES, [])) == set(types)
    monkeypatch.setattr(AdsbLolProvider, "_lol_last_ts", 0.)
    monkeypatch.setattr(AdsbLolProvider, "_lol_lock", None)
    seen = []
    async def query(url, **kwargs):
        seen.append(url)
        return (429, [], 90.) if len(seen) == 4 else (200, [], 0.)
    async def no_sleep(seconds):
        pass
    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    async def run():
        for count in (3, 1):
            provider = AdsbLolProvider(cloud=True)
            monkeypatch.setattr(provider, "_fetch_json_list", query)
            await provider.lookup_china_fleet_by_types()
            assert not await provider.lookup_by_types(["CRJ9"])
            assert provider.lol_requests == count
            assert bool(provider.retry_at) == (count == 1)
    asyncio.run(run())
    assert len(seen) == 4


def test_cloud_point_connection_is_scoped_and_keeps_pacing_and_timeout(monkeypatch):
    clients, waits, timeouts = [], [], []
    now = NOW.timestamp()

    async def get(self, url, timeout):
        assert url.startswith("https://opendata.adsb.fi/api/v3/")
        clients.append(self)
        timeouts.append(timeout)
        if len(clients) == 1:
            return httpx.Response(429, headers={"Retry-After": "4"})
        return httpx.Response(200, json={"now": now, "ac": [{"flight": "TBA6010", "seen": 1}]})

    async def wait(seconds):
        waits.append(seconds)

    async def run():
        async with AdsbLolProvider.cloud_points() as radar:
            for lat, timeout in [(31, 10), (35, 5)]:
                one, = await radar.lookup_by_point_fi_only(lat, 98, 250, timeout=timeout)
                assert one["snapshot_time"] == now and one["source"] == "adsb_fi"
            assert not clients[0].is_closed
        assert clients[0].is_closed and radar._point_client is None

    monkeypatch.setattr(AdsbLolProvider, "_fi_last_ts", 0.)
    monkeypatch.setattr(AdsbLolProvider, "_fi_lock", None)
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    monkeypatch.setattr("backend.services.providers.time.time", lambda: now)
    monkeypatch.setattr("backend.services.providers.asyncio.sleep", wait)
    asyncio.run(run())
    assert len(set(clients)) == 1 and timeouts == [10, 10, 5]
    assert waits[0] == 4 and 0 < waits[1] <= 1.15


@pytest.mark.parametrize("status,delay,seconds", [
    (429, "1200", 1200), (403, "", 1800), (503, "date", 1900),
])
def test_fi_backoff_spans_extra_western_points_and_the_next_run(monkeypatch, status, delay, seconds):
    from email.utils import formatdate
    import cloud_collect
    import radar_buffer

    now = NOW.timestamp()
    calls = []
    if delay == "date":
        delay = formatdate(now + seconds, usegmt=True)

    async def get(self, url, timeout):
        calls.append(url)
        if len(calls) == 2:
            return httpx.Response(status, headers={"Retry-After": delay})
        return httpx.Response(200, json={"now": now, "ac": [{"flight": "CSN6823"}]})

    async def wait(duration):
        assert 0 <= duration <= 1.15

    async def run():
        nonlocal now
        state, stats = {}, {}
        zones = ["cn_north", "cn_central"]
        rows = await cloud_collect._point_sweep(zones, state)
        assert rows[0][2][0]["callsign"] == "CSN6823"
        assert state == {"adsb_fi_retry_at": now + seconds, "adsb_fi_grid_skipped": 1,
                         "adsb_fi_requests": 2}
        async with AdsbLolProvider.cloud_points(state) as provider:
            assert not await radar_buffer.regional_recheck(provider, None, zones, stats=stats)
            assert not await provider.lookup_by_point_fi_only(35, 98)
            assert not provider.retry_at  # adsb.lol is still available
        assert len(calls) == 2 and stats["western_points_attempted"] == 0
        now += seconds - 1
        future = {"adsb_fi_retry_at": state["adsb_fi_retry_at"]}
        assert not await cloud_collect._point_sweep(zones, future)
        assert future["adsb_fi_grid_skipped"] == 3 and len(calls) == 2
        now += 1
        assert len(await cloud_collect._point_sweep(zones, future)) == 3
        assert len(calls) == 5 and not future["adsb_fi_retry_at"]
        assert future["adsb_fi_grid_skipped"] == 0

    monkeypatch.setattr(AdsbLolProvider, "_fi_last_ts", 0.)
    monkeypatch.setattr(AdsbLolProvider, "_fi_lock", None)
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    monkeypatch.setattr("backend.services.providers.time.time", lambda: now)
    monkeypatch.setattr("backend.services.providers.asyncio.sleep", wait)
    asyncio.run(run())


def test_fi_repeated_throttle_without_usable_header_and_no_busy_retry(monkeypatch):
    calls, waits, state = [], [], {}

    async def get(self, url, timeout):
        calls.append(url)
        return httpx.Response(429, headers={"Retry-After": "nan" if len(calls) == 1 else "invalid"})

    async def wait(duration):
        waits.append(duration)

    async def run():
        async with AdsbLolProvider.cloud_points(state) as provider:
            assert not await provider.lookup_by_point_fi_only(35, 98)
            assert not await provider.lookup_by_point_fi_only(32, 108)
        assert len(calls) == 2 and waits == [2.5]
        assert state["adsb_fi_retry_at"] == NOW.timestamp() + 60

    monkeypatch.setattr(AdsbLolProvider, "_fi_last_ts", 0.)
    monkeypatch.setattr(AdsbLolProvider, "_fi_lock", None)
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    monkeypatch.setattr("backend.services.providers.time.time", lambda: NOW.timestamp())
    monkeypatch.setattr("backend.services.providers.asyncio.sleep", wait)
    asyncio.run(run())


def test_primary_deadline_keeps_collected_points_and_closes_active_client(monkeypatch):
    from cloud_collect import _point_sweep

    calls, state = [], {}

    async def get(self, url, timeout):
        calls.append(self)
        if len(calls) == 2:
            await asyncio.Event().wait()
        return httpx.Response(200, json={"ac": [{"flight": "TBA9917"}]})

    async def wait(duration):
        pass

    monkeypatch.setattr(AdsbLolProvider, "_fi_last_ts", 0.)
    monkeypatch.setattr(AdsbLolProvider, "_fi_lock", None)
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    monkeypatch.setattr("backend.services.providers.asyncio.sleep", wait)
    rows = asyncio.run(_point_sweep(["cn_north", "cn_central"], state, seconds=0.5))
    assert len(rows) == 1 and rows[0][2][0]["callsign"] == "TBA9917"
    assert len(calls) == 2 and calls[0].is_closed
    assert state["adsb_fi_grid_skipped"] == 2 and state["adsb_fi_requests"] == 2


def test_optional_lookup_timeout_keeps_other_sources_and_does_not_cache_failed_routes():
    from cloud_collect import _parallel_lookups

    stopped = []
    active = set()

    async def source(name):
        active.add(name)
        if name == "slow":
            try:
                await asyncio.Event().wait()
            finally:
                stopped.append(name)
        if name == "failed":
            raise httpx.ReadTimeout("offline")
        if name == "TBA9917":
            await asyncio.sleep(0)
            return name, {"found": True}
        return [name]

    async def run():
        checks, arrivals, routes = await _parallel_lookups(
            ["slow", "TBA9917", "failed"], source, source("west"), source("TPE"), seconds=0.1)
        assert checks == ["west"] and arrivals == ["TPE"]
        assert routes == [("TBA9917", {"found": True})]
        assert stopped == ["slow"] and len(active) == 5
        assert await _parallel_lookups([], source, source("failed"), source("TPE")) == ([], ["TPE"], [])

    asyncio.run(run())


def test_collector_cancel_stops_all_optional_jobs():
    from cloud_collect import _parallel_lookups

    async def run():
        started, stopped, all_started = [], [], asyncio.Event()

        async def blocked(name):
            started.append(name)
            if len(started) == 3:
                all_started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.append(name)

        sweep = asyncio.create_task(_parallel_lookups(["route"], blocked, blocked("fi"), blocked("TPE")))
        await asyncio.wait_for(all_started.wait(), timeout=1)
        sweep.cancel()
        with pytest.raises(asyncio.CancelledError):
            await sweep
        assert sorted(stopped) == ["TPE", "fi", "route"]

    asyncio.run(run())


def test_old_payload_cannot_look_like_a_live_fix(monkeypatch):
    stamp = NOW.timestamp()
    async def get(self, url):
        return httpx.Response(200, json={"now": stamp*1000, "ac": [{"seen": 1, "seen_pos": 2}]})
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    monkeypatch.setattr("backend.services.providers.time.time", lambda: NOW.timestamp())
    provider = AdsbLolProvider(cloud=True)
    for expected in (stamp, None):
        status, batch, _ = asyncio.run(provider._fetch_json_list("https://example.invalid/", 1, "adsb_lol"))
        assert status == 200 and batch[0]["seen_pos"] == 2 and batch[0]["snapshot_time"] == expected
        stamp -= 3600
