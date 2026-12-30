"""Automated test suite for AeroPattern core engine, importer, and FastAPI endpoints."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.aviation_ref import (
    flight_no_to_callsign,
    normalize_aircraft_code,
    normalize_flight_no,
    normalize_registration,
)
from backend.database import (
    clear_demo_records,
    get_conn,
    get_db_stats,
    init_db,
    prune_old_records,
    upsert_flight_record,
)
from backend.main import app
from backend.seed_data import seed_initial_data
from backend.services.analytics import analyze_flight_pattern, analyze_registration, compare_route
from backend.services.importer import commit_imported_records, parse_pasted_text


def test_aviation_normalization():
    assert normalize_flight_no("mu 5101") == "MU5101"
    assert normalize_flight_no("CCA1501") == "CA1501"
    assert flight_no_to_callsign("MU5101") == "CES5101"
    assert flight_no_to_callsign("CA1831") == "CCA1831"
    assert normalize_aircraft_code("A350-900") == "A359"
    assert normalize_aircraft_code("787-9") == "B789"
    assert normalize_aircraft_code("COMAC C919") == "C919"
    assert normalize_registration("b919a") == "B-919A"


def test_db_seed_priority_and_analytics(tmp_path: Path):
    db_file = tmp_path / "test.db"
    init_db(db_file)
    res = seed_initial_data(db_path=db_file, force_demo_flights=True)
    assert res["demo_flights_seeded"] > 200
    assert res["fleet_upserted"] >= 20

    # CA1501 should show weekday pattern (B748/A359/A333)
    ca1501 = analyze_flight_pattern("CA1501", days=60, include_demo=True, db_path=db_file)
    assert ca1501["found"] is True
    assert ca1501["widebody_rate"] == 100.0
    assert len(ca1501["weekday_matrix"]) == 7

    # CZ3101 should trigger high-severity widebody->narrowbody change-point alert
    cz3101 = analyze_flight_pattern("CZ3101", days=60, include_demo=True, db_path=db_file)
    assert cz3101["found"] is True
    assert cz3101["change_point"]["detected"] is True
    assert cz3101["change_point"]["is_downgrade_to_narrowbody"] is True

    # MU9191 should be 100% C919 with S stability grade
    mu9191 = analyze_flight_pattern("MU9191", days=60, include_demo=True, db_path=db_file)
    assert mu9191["dominant_aircraft"] == "C919"
    assert mu9191["stability_grade"] == "S"

    # Route comparison SHA -> PEK
    rt = compare_route("SHA", "PEK", days=60, include_demo=True, db_path=db_file)
    assert rt["flight_count"] >= 3
    assert rt["best_widebody"] is not None

    # Registration tracking B-919A
    reg = analyze_registration("B-919A", days=90, include_demo=True, db_path=db_file)
    assert reg["found_in_fleet"] is True
    assert reg["fleet"]["is_special_livery"] == 1
    assert reg["total_records"] > 0

    # Source priority: real manual_import overrides demo, demo never downgrades real
    with get_conn(db_file) as conn:
        first_date = mu9191["records"][0]["flight_date"]
        s1 = upsert_flight_record(
            conn,
            {
                "flight_no": "MU9191",
                "flight_date": first_date,
                "origin": "SHA",
                "destination": "TFU",
                "actual_aircraft": "C919",
                "registration": "B-919A",
                "source": "manual_import",
            },
        )
        assert s1 == "updated"
        s2 = upsert_flight_record(
            conn,
            {
                "flight_no": "MU9191",
                "flight_date": first_date,
                "origin": "SHA",
                "destination": "TFU",
                "actual_aircraft": "A320",
                "source": "demo",
            },
        )
        assert s2 == "skipped"

    deleted = clear_demo_records(db_file)
    assert deleted > 0
    stats = get_db_stats(db_file)
    assert stats["demo_records"] == 0
    assert stats["real_records"] == 1


def test_livery_stats_count_only_visible_flights_and_keep_empty_aircraft(tmp_path: Path):
    from backend.services.analytics import list_special_liveries
    db = tmp_path / "liveries.db"
    init_db(db)
    with get_conn(db) as conn:
        conn.executemany("""INSERT INTO aircraft_fleet
            (registration,aircraft_icao,is_special_livery,updated_at) VALUES (?, ?, ?, '0')""",
            [("B-1234", "B738", 1), ("B-5678", "A319", 1), ("B-9999", "A320", 0)])
        sample = dict(flight_no="CA1234", callsign="CCA1234", flight_date="2026-12-28",
                      registration="B-1234", actual_aircraft="B738", source="adsb_lol")
        upsert_flight_record(conn, dict(sample, origin="PEK", destination="XIY"))
        upsert_flight_record(conn, dict(sample, origin="", destination="", status="route_pending"))
        upsert_flight_record(conn, dict(sample, flight_date="2026-12-29", origin="XIY", destination="URC"))
    rows = list_special_liveries(db)
    assert [(r["registration"], r["record_count"], r["last_flight_date"]) for r in rows] == [
        ("B-5678", 0, None), ("B-1234", 2, "2026-12-29")]


def test_smart_text_and_csv_importer(tmp_path: Path):
    db_file = tmp_path / "imp.db"
    init_db(db_file)

    raw_text = """
    2026-12-18 MU5101 SHA-PEK A359 B-304D
    17 Dec 2026 | SHA -> PEK | A350-900 (B-305X)
    12月16日 MU5101 777-300ER B-2001
    """
    parsed = parse_pasted_text(raw_text, default_flight_no="MU5101", default_origin="SHA", default_dest="PEK")
    assert parsed["parsed_count"] == 3
    codes = [r["actual_aircraft"] for r in parsed["records"]]
    assert codes == ["A359", "A359", "B77W"]

    res = commit_imported_records(parsed["records"], source="manual_import", db_path=db_file)
    assert res["inserted"] == 3

    csv_text = "date,flight,origin,dest,aircraft,reg\n2026-12-15,CA1501,PEK,SHA,747-8,B-2485\n"
    parsed_csv = parse_pasted_text(csv_text)
    assert parsed_csv["parsed_count"] == 1
    assert parsed_csv["records"][0]["actual_aircraft"] == "B748"
    assert parsed_csv["records"][0]["registration"] == "B-2485"


def test_fastapi_endpoints():
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/").status_code == 200
        assert client.get("/static/vendor/echarts.min.js").status_code == 200

        r_flight = client.get("/api/flights/CA1501?days=30&include_demo=false")
        assert r_flight.status_code == 200
        assert "found" in r_flight.json()

        r_route = client.get("/api/routes/compare?origin=SHA&destination=PEK&days=30&include_demo=false")
        assert r_route.status_code == 200
        assert "flights" in r_route.json()

        r_liv = client.get("/api/aircraft/liveries")
        assert r_liv.status_code == 200
        assert len(r_liv.json()["liveries"]) >= 8

        r_watch = client.get("/api/watchlist")
        assert r_watch.status_code == 200
        assert len(r_watch.json()["items"]) >= 4
        assert len(r_watch.json()["zones"]) >= 5

        r_set = client.get("/api/settings")
        assert r_set.status_code == 200
        assert "deepseek" in r_set.json()["settings"]["ai"]["providers"]
        assert r_set.json()["settings"]["collector"]["retention_days"] == 30


def test_rolling_30_day_retention_prune(tmp_path: Path):
    from datetime import date, timedelta

    db_file = tmp_path / "prune.db"
    init_db(db_file)
    old_date = (date.today() - timedelta(days=45)).isoformat()
    recent_date = (date.today() - timedelta(days=5)).isoformat()
    with get_conn(db_file) as conn:
        upsert_flight_record(
            conn,
            {
                "flight_no": "MU5101",
                "flight_date": old_date,
                "origin": "SHA",
                "destination": "PEK",
                "actual_aircraft": "A359",
                "source": "adsb_lol",
            },
        )
        upsert_flight_record(
            conn,
            {
                "flight_no": "MU5101",
                "flight_date": recent_date,
                "origin": "SHA",
                "destination": "PEK",
                "actual_aircraft": "A359",
                "source": "adsb_lol",
            },
        )

    res = prune_old_records(retention_days=30, db_path=db_file)
    assert res["deleted_flights"] == 1
    stats = get_db_stats(db_file)
    assert stats["total_records"] == 1


def test_cloud_sync_imports_daily_json_and_prunes_old(tmp_path: Path):
    import json
    from datetime import date, timedelta

    from backend.services.cloud_sync import sync_cloud_data

    db_file = tmp_path / "sync.db"
    init_db(db_file)
    flights_dir = tmp_path / "flights"
    flights_dir.mkdir()

    today_s = date.today().isoformat()
    old_s = (date.today() - timedelta(days=45)).isoformat()

    (flights_dir / f"{today_s}.json").write_text(
        json.dumps([
            {
                "flight_no": "MU544",
                "callsign": "CES544",
                "airline_iata": "MU",
                "flight_date": today_s,
                "origin": "SIN",
                "destination": "PVG",
                "actual_aircraft": "B77W",
                "registration": "B-2001",
                "icao_hex": "780CAE",
                "source": "adsb_lol",
            }
        ]),
        encoding="utf-8",
    )
    (flights_dir / f"{old_s}.json").write_text(
        json.dumps([
            {
                "flight_no": "CA1501",
                "flight_date": old_s,
                "origin": "PEK",
                "destination": "SHA",
                "actual_aircraft": "B748",
                "registration": "B-2485",
                "source": "adsb_lol",
            }
        ]),
        encoding="utf-8",
    )

    res = sync_cloud_data(pull_git=False, db_path=db_file, flights_dir=flights_dir)
    assert res["ok"] is True
    assert res["files_read"] == 1  # old file beyond 30 days skipped automatically
    assert res["inserted"] == 1
    assert res["stats"]["real_records"] == 1


def test_build_pages_static_site(tmp_path: Path):
    import json
    from datetime import date

    from build_pages import build_pages

    flights_dir = tmp_path / "flights"
    flights_dir.mkdir()
    today_s = date.today().isoformat()
    (flights_dir / f"{today_s}.json").write_text(
        json.dumps([
            {
                "flight_no": "SQ801",
                "flight_date": today_s,
                "origin": "PEK",
                "destination": "SIN",
                "actual_aircraft": "B78X",
                "registration": "9V-SCU",
                "airline_iata": "SQ",
            }
        ]),
        encoding="utf-8",
    )
    out_dir = tmp_path / "site_out"
    res = build_pages(out_dir=out_dir, flights_dir=flights_dir)
    assert res["records"] == 1
    assert (out_dir / "index.html").exists()
    assert (out_dir / "vendor" / "echarts.min.js").exists()
    bundle = json.loads((out_dir / "data" / "bundle.json").read_text("utf-8"))
    assert bundle["stats"]["total_records"] == 1
    assert bundle["records"][0][0] == "SQ801"


def test_account_auth_rules_and_uniqueness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import asyncio
    from backend.services import auth_service
    from backend.services.auth_service import login_account, register_account, validate_username_password

    # Isolate from live Cloudflare Worker & local data/settings.json session
    saved_sessions: list[dict] = []
    monkeypatch.setattr(auth_service, "get_auth_api_base", lambda: "")
    monkeypatch.setattr(auth_service, "_save_session", lambda s: saved_sessions.append(s))

    # Password policy: 8-15 chars, at least 1 ASCII letter and 1 digit
    assert validate_username_password("飞友1号", "abc1234") is not None  # too short (7)
    assert validate_username_password("飞友1号", "abcd123456789012") is not None  # too long (16)
    assert validate_username_password("飞友1号", "12345678") is not None  # no letter
    assert validate_username_password("飞友1号", "abcdefgh") is not None  # no digit
    assert validate_username_password("飞友1号", "Aero2026") is None  # valid (8)
    assert validate_username_password("AvGeek_CN", "a12345678901234") is None  # valid (15)

    db_file = tmp_path / "auth.db"
    init_db(db_file)

    async def _run():
        r1 = await register_account("AvGeek", "Aero2026", db_path=db_file)
        assert r1["ok"] is True
        # Duplicate username (case-insensitive) must be rejected
        r_dup = await register_account("avgeek", "Pass12345", db_path=db_file)
        assert r_dup["ok"] is False
        assert "占用" in r_dup["error"]
        # Wrong password rejected
        r_bad = await login_account("AvGeek", "Wrong1234", db_path=db_file)
        assert r_bad["ok"] is False
        # Correct password succeeds
        r_ok = await login_account("AvGeek", "Aero2026", db_path=db_file)
        assert r_ok["ok"] is True
        assert r_ok["user"]["username"] == "AvGeek"

    asyncio.run(_run())


def test_tar1090_enrichment_china_filters_and_popular_ranking(tmp_path: Path):
    from backend.services.analytics import list_popular_routes
    from backend.services.collector import is_china_related, is_valid_commercial_callsign
    from backend.services.providers import Tar1090AircraftIndex

    # 1. Tar1090AircraftIndex enriches missing registration and UNKNOWN aircraft type
    idx = Tar1090AircraftIndex(cache_dir=tmp_path)
    idx.aircraft["780002"] = ("B-1655", "A320")
    ac = {"hex": "780002", "registration": "", "aircraft_icao": "UNKNOWN", "aircraft_name": "未知机型", "is_widebody": False}
    enriched = idx.enrich_aircraft(ac)
    assert enriched["registration"] == "B-1655"
    assert enriched["aircraft_icao"] == "A320"
    assert enriched["is_widebody"] is False

    # 2. Callsign & China-related detection
    assert is_valid_commercial_callsign("CA1501") is True
    assert is_valid_commercial_callsign("3U3838") is True
    assert is_valid_commercial_callsign("CCA1501") is True
    assert is_valid_commercial_callsign("B65AP") is False
    assert is_china_related("UNKNOWN1", "", icao_hex="781234") is True
    assert is_china_related("DLH720", "D-AIMA", origin="FRA", dest="MUC", icao_hex="3C65A1") is False

    # 3. list_popular_routes ranks domestic CN routes ahead of higher-volume overseas routes
    db_file = tmp_path / "pop.db"
    init_db(db_file)
    with get_conn(db_file) as conn:
        for i in range(5):
            upsert_flight_record(
                conn,
                {
                    "flight_no": f"KE{100 + i}",
                    "flight_date": "2026-12-20",
                    "origin": "CJU",
                    "destination": "GMP",
                    "actual_aircraft": "B738",
                    "source": "adsb_lol",
                },
            )
        upsert_flight_record(
            conn,
            {
                "flight_no": "MU5101",
                "flight_date": "2026-12-20",
                "origin": "SHA",
                "destination": "PEK",
                "actual_aircraft": "A359",
                "source": "adsb_lol",
            },
        )
    routes = list_popular_routes(include_demo=False, db_path=db_file)
    assert len(routes) == 2
    assert routes[0]["origin"] == "SHA" and routes[0]["destination"] == "PEK"
    assert routes[1]["origin"] == "CJU" and routes[1]["destination"] == "GMP"
