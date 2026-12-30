"""Offline regression cases for registration-specific airframe corrections."""
import json

import pytest

from backend.airframe_registry import REGISTERED_MODELS, US_CORRECTIONS
from backend.aviation_ref import (AIRCRAFT_TYPES, REGIONAL_TYPES, aircraft_display, airframe_correction,
                                  get_aircraft_info, normalize_aircraft_code)
from backend.database import get_conn, init_db, upsert_flight_record
from backend.flight_dedupe import client_records
from backend.services.cloud_sync import _sync_snapshots


def test_us_corrections_require_the_specific_radio_tail_and_report():
    for (reg, hx, original), (code, url) in US_CORRECTIONS.items():
        assert original != code and code in AIRCRAFT_TYPES
        assert url.startswith(("https://www.faa.gov/", "https://www.flightradar24.com/data/aircraft/"))
        assert airframe_correction(reg, hx, original, "2026-12-20") == (code, url)
        for d in ("2025-12-29", "2026-12-19", "2026-12-43", "unknown"):
            assert not airframe_correction(reg, hx, original, d)
        assert not airframe_correction(reg, "FFFFFF", original)
        assert not airframe_correction("N11111", hx, original)
        assert not airframe_correction(reg, hx, code)
        assert not airframe_correction(reg, hx, "UNKNOWN")
    assert not airframe_correction("N8713M", "ABFCDA", "B38M")
    assert "E75L" in REGIONAL_TYPES and "J328" in REGIONAL_TYPES


@pytest.mark.parametrize("tail,hx,wrong,correct", [
    ("N395DC", "A495AA", "D328", "J328"),
    ("N398DC", "A4A0CF", "D328", "J328"),
    ("N320BK", "A36E73", "E170", "E75L"),
    ("N347JT", "A3D829", "E195", "E75L"),
    ("N342DU", "A3C51A", "A333", "BCS3"),
    ("N37536", "A4493E", "B38M", "B39M"),
    ("N8773Q", "AC1327", "B738", "B38M"),
])
def test_known_airframe_keeps_prior_flight_and_photographic_identity(tail, hx, wrong, correct):
    day = "2026-12-24"
    r = dict(flight_no="OO1234", origin="DEN", destination="TEX", actual_aircraft=wrong,
             source="adsb_trace", registration=tail, icao_hex=hx, flight_date=day)
    row, = client_records([r], day)
    assert row["actual_aircraft"] == correct and row["prior_observations"] == [r]
    assert row["registration"] == tail and row["icao_hex"] == hx
    assert row["model_source"] == "airframe_reference"
    assert client_records([row], day) == [row]
    assert r["actual_aircraft"] == wrong
    for source in ("manual_import", "ai_vision_import", "demo"):
        other = dict(r, source=source)
        assert client_records([other], day) == [other]


def test_registry_labels_are_not_new_icao_codes():
    assert normalize_aircraft_code("CRJ-550") == normalize_aircraft_code("CRJ-700") == "CRJ7"
    assert aircraft_display("CRJ7")["short"] == "CRJ-550 / 700"
    assert "N563GJ" in aircraft_display("CRJ7")["variants"]["CRJ-550"]
    assert "N241BA" in aircraft_display("C208")["variants"]["Cessna 208B"]
    assert "N810MG" in aircraft_display("B38M")["variants"]["737-8-200"]
    assert aircraft_display("B738")["short"] == "737-800"
    assert not get_aircraft_info("BCS3")["is_widebody"]
    for code, labels in REGISTERED_MODELS.items():
        assert code in AIRCRAFT_TYPES
        regs = [r for group in labels.values() for r in group]
        assert len(regs) == len(set(regs))


def test_legacy_snapshot_replays_once_preserving_sqlite_id_and_original(tmp_path, monkeypatch):
    from backend.services import cloud_sync
    day = "2026-12-26"
    monkeypatch.setattr(cloud_sync, "load_settings", lambda: {"collector": {"retention_days": 0}})
    monkeypatch.setattr(cloud_sync, "get_cloud_status", lambda: {})
    db, data = tmp_path / "local.sqlite", tmp_path / "cloud_data" / "flights"
    data.mkdir(parents=True)
    init_db(db)
    row = dict(flight_no="LYM3712", callsign="LYM3712", flight_date=day, origin="DEN", destination="TEX",
               actual_aircraft="D328", registration="N395DC", source="adsb_trace", icao_hex="A495AA")
    path = data / (day + ".json")
    raw = json.dumps([row]).encode()
    path.write_bytes(raw)
    with get_conn(db) as c:
        upsert_flight_record(c, dict(row, icao_hex=""))
        old_id = c.execute("SELECT id FROM flight_records").fetchone()[0]
    assert _sync_snapshots(db, data, automatic=True)["updated"] == 1
    assert not _sync_snapshots(db, data, automatic=True)["updated"]
    with get_conn(db) as c:
        result = c.execute("SELECT id,actual_aircraft,registration FROM flight_records").fetchall()
        assert [tuple(x) for x in result] == [(old_id, "J328", "N395DC")]
        backup, = c.execute("SELECT * FROM flight_record_history").fetchall()
        assert json.loads(backup[2])["actual_aircraft"] == "D328"
    assert path.read_bytes() == raw
