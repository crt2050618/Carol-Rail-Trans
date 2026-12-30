"""Dated transponder corrections and cross-source synchronization."""
from copy import deepcopy
import hashlib
import json

import pytest

from backend.aviation_ref import dated_airframe, get_aircraft_info
from backend.database import get_conn, init_db, upsert_flight_record
from backend.flight_dedupe import client_records, deduplicate
from backend.services import cloud_sync

DAY = "2026-12-28"
RAW = dict(flight_date=DAY, flight_no="BR004", origin="TPE", destination="SFO",
           callsign="EVA004", icao_hex="89913F", registration="B-15237",
           actual_aircraft="DH8C", source="adsb_fi", status="observed")


@pytest.mark.parametrize("cs,fn,hx,tail,model,new,confirmed", [
    ("CQH7137", "9C7137", "782472", "B-32SK", "PA27", "B-32SK", "A20N"),
    ("EVA004", "BR004", "89913F", "B-15237", "DH8C", "B-17889", "B789"),
    ("SJX012", "JX12", "899145", "B-17010", "AT76", "B-58555", "A35K"),
    ("POE514", "PD514", "C0616E", "C-GKXH", "DH8D", "C-GKXH", "E295"),
    ("POE519", "PD519", "C06173", "C-GKXM", "DH8D", "C-GKXM", "E295"),
    ("POE784", "PD784", "C06183", "C-GKYC", "DH8D", "C-GKYC", "E295"),
])
def test_only_dated_readers_project_an_exact_feed_discrepancy(cs, fn, hx, tail, model, new, confirmed):
    row = dict(RAW, callsign=cs, flight_no=fn, icao_hex=hx, registration=tail, actual_aircraft=model)
    original = deepcopy(row)
    projected, = client_records([row], DAY)
    assert (projected["registration"], projected["actual_aircraft"]) == (new, confirmed)
    assert (projected["reported_registration"], projected["reported_aircraft"]) == (tail, model)
    assert projected["model_url"].startswith("https://")
    assert projected["is_widebody"] == get_aircraft_info(confirmed)["is_widebody"]
    assert dated_airframe(projected) is projected
    assert all(projected[k] == row[k] for k in original if k not in ("registration", "actual_aircraft"))
    assert deduplicate([row], DAY) == [original] and row == original


def test_do_not_apply_to_other_dates_sources_aircraft_or_calls():
    for change in (dict(flight_date="2025-10-19"), dict(flight_date="2026-12-32"),
                   dict(flight_date=""), dict(icao_hex="89913E"), dict(callsign="EVA004A"),
                   dict(callsign="UIA004"), dict(flight_no="BR88"), dict(registration="B-17889"),
                   dict(source="manual_import"), dict(source="airline_3u"), dict(actual_aircraft="AT76")):
        row = dict(RAW, **change)
        assert dated_airframe(row) is row
    assert dated_airframe(RAW, "2026-12-27") is RAW


@pytest.mark.parametrize("record,expected", [
    (RAW, ("B-17889", "B789", 1)),
    (dict(RAW, flight_no="9C7137", callsign="CQH7137", origin="CGO", destination="YIN",
          icao_hex="782472", registration="B-32SK", actual_aircraft="PA27"), ("B-32SK", "A20N", 0)),
])
def test_older_snapshot_replayed_without_changing_source_bytes(tmp_path, monkeypatch, record, expected):
    db, folder = tmp_path / "db", tmp_path / "flights"
    folder.mkdir()
    init_db(db)
    monkeypatch.setattr(cloud_sync, "load_settings", lambda: {"collector": {"retention_days": 0}})
    f = folder / (DAY + ".json")
    f.write_text(json.dumps([record]), encoding="utf8")
    raw = f.read_bytes()
    with get_conn(db) as c:
        # Before the correction existed the local table had no ICAO column.
        upsert_flight_record(c, dict(record, icao_hex=""))
        before = dict(c.execute("SELECT * FROM flight_records").fetchone())
        c.execute("INSERT INTO snapshot_checkpoints VALUES (?,?,1,1)",
                  (DAY, "8:" + hashlib.sha256(raw).hexdigest()))
    result = cloud_sync._sync_snapshots(db, folder, automatic=True)
    assert result["updated"] == 1 and result["inserted"] == 0
    assert cloud_sync._sync_snapshots(db, folder, automatic=True)["cached_days"] == 1
    assert f.read_bytes() == raw
    with get_conn(db) as c:
        saved, = c.execute("SELECT * FROM flight_records")
        assert (saved["id"], saved["registration"], saved["actual_aircraft"], saved["is_widebody"]) == (
            before["id"], *expected)
        prior, = c.execute("SELECT prior_json FROM flight_record_history")
        assert json.loads(prior[0]) == before


def test_pending_route_can_update_its_dated_model_without_reopening_the_leg(tmp_path, monkeypatch):
    db, folder = tmp_path / "db", tmp_path / "flights"
    folder.mkdir()
    init_db(db)
    monkeypatch.setattr(cloud_sync, "load_settings", lambda: {"collector": {"retention_days": 0}})
    row = dict(RAW, flight_no="9C6777", callsign="CQH6777", origin="DLC", destination="NNG",
               icao_hex="782472", registration="B-32SK", actual_aircraft="PA27", status="route_pending")
    f = folder / (DAY + ".json")
    f.write_text(json.dumps([row]), encoding="utf8")
    raw = f.read_bytes()
    with get_conn(db) as conn:
        upsert_flight_record(conn, dict(row, icao_hex="", notes="original"))
        original = dict(conn.execute("SELECT * FROM flight_records").fetchone())
        for change in ({"icao_hex": "782473"}, {"callsign": "CQH1122"}, {"registration": "B-32KK"},
                       {"actual_aircraft": "B738"}, {"status": "landed"}):
            incoming = dict(row, actual_aircraft="A20N")
            incoming.update(change)
            assert upsert_flight_record(conn, incoming) == "skipped"
        conn.execute("INSERT INTO snapshot_checkpoints VALUES (?,?,1,1)",
                     (DAY, "9:" + hashlib.sha256(raw).hexdigest()))
    synced = cloud_sync._sync_snapshots(db, folder, automatic=True)
    assert (synced["updated"], synced["inserted"]) == (1, 0)
    assert cloud_sync._sync_snapshots(db, folder, automatic=True)["cached_days"] == 1
    with get_conn(db) as conn:
        saved = dict(conn.execute("SELECT * FROM flight_records").fetchone())
        assert saved["actual_aircraft"] == "A20N" and saved["status"] == "route_pending"
        assert all(saved[k] == original[k] for k in original.keys() - {"updated_at", "actual_aircraft", "aircraft_subtype"})
        history, = conn.execute("SELECT prior_json FROM flight_record_history")
        assert json.loads(history[0]) == original
    assert f.read_bytes() == raw


def test_verified_model_can_correct_stronger_radar_without_replacing_it(tmp_path):
    db = tmp_path / "db"
    init_db(db)
    data = dict(flight_no="TV9941", callsign="TBA9941", flight_date=DAY, origin="CTU", destination="XMN",
                actual_aircraft="A319", registration="B-32AJ", source="adsb_fi", status="active",
                notes="local", dep_time_actual="11:07")
    report = dict(data, source="opensky", status="landed", icao_hex="781DFA", actual_aircraft="A19N",
                  notes="remote", dep_time_actual="")
    with get_conn(db) as c:
        upsert_flight_record(c, data)
        original = dict(c.execute("SELECT * FROM flight_records").fetchone())
        for change in [dict(icao_hex="781DFB"), dict(registration="B-32KK"), dict(destination="TFU"),
                       dict(callsign="TBA9942")]:
            assert upsert_flight_record(c, dict(report, **change)) == "skipped"
        assert upsert_flight_record(c, report) == "updated"
        assert upsert_flight_record(c, report) == "skipped"
        fixed = dict(c.execute("SELECT * FROM flight_records").fetchone())
        assert fixed["actual_aircraft"] == "A19N"
        for field in original.keys() - {"actual_aircraft", "aircraft_subtype", "updated_at"}:
            assert fixed[field] == original[field]
        history, = c.execute("SELECT prior_json FROM flight_record_history")
        assert json.loads(history[0]) == original
        # A warning about a through route can still quarantine the route
        # without changing the operating aircraft.
        c.execute("UPDATE flight_records SET actual_aircraft='A319'")
        assert upsert_flight_record(c, dict(report, status="route_pending")) == "updated"
        assert tuple(c.execute("SELECT status,actual_aircraft FROM flight_records").fetchone()) == (
            "route_pending", "A319")
        for source in ("manual_import", "ai_vision_import", "airline_tv"):
            c.execute("UPDATE flight_records SET source=?,status='active',actual_aircraft='A319'", (source,))
            assert upsert_flight_record(c, report) == "skipped"
            assert c.execute("SELECT actual_aircraft FROM flight_records").fetchone()[0] == "A319"
