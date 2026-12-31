"""Repeatable crash, cache invalidation and export checks without network access."""
import json
from datetime import date, timedelta

import pytest

from backend.database import get_conn, init_db, upsert_aircraft_fleet, upsert_flight_record
from backend.services import cloud_sync as sync
from backend.services.cloud_git import SyncError

DAY = date.today().isoformat()
PREV = (date.today() - timedelta(days=1)).isoformat()
ROW = dict(flight_no="EU2715", origin="CTU", destination="KGT", actual_aircraft="A319",
           registration="B-1234", source="adsb_lol")


class Publisher:
    def check(self):
        return None

    def publish(self, paths):
        self.paths = paths
        return bool(paths)


@pytest.fixture
def snapshots(tmp_path, monkeypatch):
    db, files = tmp_path/"local.sqlite", tmp_path/"cloud_data"/"flights"
    init_db(db)
    files.mkdir(parents=True)
    monkeypatch.setattr(sync, "load_settings", lambda: {})
    monkeypatch.setattr(sync, "get_cloud_status", lambda: {})
    for d in (PREV, DAY):
        (files/(d+".json")).write_text(json.dumps([dict(ROW, flight_date=d)]), encoding="utf8")
    return db, files


def run(pair, publisher=None):
    return sync._sync_snapshots(*pair, publisher or Publisher(), True, automatic=True)


def test_verified_fleet_label_migration_ignores_custom_and_manual_rows(tmp_path):
    db = tmp_path / "fleet.sqlite"
    init_db(db)
    with get_conn(db) as c:
        c.execute("DELETE FROM migration_history WHERE name='fleet_labels_20261230'")
        for reg, hx, source, label in [
            ("B-323J", "781B77", "airline_tv", "空客 A319"),
            ("B-320F", "7819D9", "manual_import", "空客 A319"),
            ("B-322D", "781AFF", "adsb_lol", "自定义备注机型"),
            ("B-320G", "7819DB", "adsb_lol", "空客 A319"),
        ]:
            c.execute("""INSERT INTO aircraft_fleet
                         (registration,icao_hex,aircraft_icao,aircraft_name,livery_name,photo_url,notes,source,updated_at)
                         VALUES (?,?, 'A19N', ?, 'custom', 'photo','note',?, 'day')""", (reg, hx, label, source))
    init_db(db)
    init_db(db)
    with get_conn(db) as c:
        rows = {r["registration"]: dict(r) for r in c.execute("SELECT * FROM aircraft_fleet")}
        assert rows["B-323J"]["aircraft_name"] == "空客 A319ceo"
        assert rows["B-323J"]["aircraft_icao"] == "A319"
        assert all(rows[reg]["updated_at"] == "day" for reg in ("B-320F", "B-322D", "B-320G"))
        upsert_aircraft_fleet(c, dict(registration="B-323J", icao_hex="781B77", aircraft_icao="A19N",
                                      aircraft_name="空客 A319neo", source="adsb_fi"))
        r = c.execute("SELECT * FROM aircraft_fleet WHERE registration='B-323J'").fetchone()
        assert (r["aircraft_icao"], r["aircraft_name"]) == ("A319", "空客 A319ceo")
        assert (r["livery_name"], r["photo_url"], r["notes"]) == ("custom", "photo", "note")


def test_cz_max_identity_updates_old_radar_only_on_matching_hex_and_dates(tmp_path, monkeypatch):
    import hashlib
    from backend.aviation_ref import airframe_correction, get_aircraft_info
    from backend.flight_dedupe import deduplicate

    day = "2026-12-20"
    db, files = tmp_path / "local.sqlite", tmp_path / "flights"
    files.mkdir()
    init_db(db)
    monkeypatch.setattr(sync, "load_settings", lambda: {"collector": {"retention_days": 0}})
    row = dict(flight_no="CZ6981", callsign="CSN6981", flight_date=day, origin="URC",
               destination="SHA", registration="B-228T", icao_hex="78240B",
               actual_aircraft="B77L", source="adsb_lol")
    identity = ("B-228T", "78240B", "B77L")
    expected = airframe_correction(*identity, "2026-12-22")
    assert expected[0] == "B38M" and "b-228t" in expected[1]
    assert airframe_correction(*identity) == expected
    for change in (dict(registration="B-228P"), dict(icao_hex="78240C"), dict(source="manual_import"),
                   dict(actual_aircraft="B77W"), dict(flight_date="2026-05-31"), dict(flight_date="2026-12-32")):
        other = dict(row, **change)
        assert deduplicate([other]) == [other]
    confirmed, = deduplicate([row])
    assert confirmed["actual_aircraft"] == "B38M" and confirmed["prior_observations"] == [row]
    assert deduplicate([confirmed]) == [confirmed]

    raw = json.dumps([row]).encode()
    (files / (day + ".json")).write_bytes(raw)
    with get_conn(db) as c:
        c.execute("DELETE FROM migration_history WHERE name='fleet_labels_20261231b'")
        upsert_flight_record(c, dict(row, icao_hex=""))
        saved = dict(c.execute("SELECT * FROM flight_records").fetchone())
        c.execute("INSERT INTO snapshot_checkpoints VALUES (?,?,1,1)",
                  (day, "10:" + hashlib.sha256(raw).hexdigest()))
        c.execute("""INSERT OR REPLACE INTO aircraft_fleet
                     (registration,icao_hex,aircraft_icao,aircraft_name,is_widebody,notes,source,updated_at)
                     VALUES ('B-228T','78240B','B77L','B77L',1,'keep','adsb_lol','day')""")
    init_db(db)
    with get_conn(db) as c:
        meta = c.execute("SELECT aircraft_icao, aircraft_name, is_widebody, notes FROM aircraft_fleet "
                         "WHERE registration='B-228T'").fetchone()
        assert tuple(meta) == ("B38M", get_aircraft_info("B38M")["name"], 0, "keep")
    assert sync._sync_snapshots(db, files, automatic=True)["updated"] == 1
    assert sync._sync_snapshots(db, files, automatic=True)["cached_days"] == 1
    with get_conn(db) as c:
        result = c.execute("SELECT id,actual_aircraft,is_widebody FROM flight_records "
                           "WHERE registration='B-228T'").fetchone()
        assert tuple(result) == (saved["id"], "B38M", 0)
        history, = c.execute("SELECT prior_json FROM flight_record_history")
        assert json.loads(history[0]) == saved


def test_reapply_new_type_references_once_even_if_snapshot_bytes_are_unchanged(snapshots):
    import hashlib
    db, files = snapshots
    data = dict(ROW, flight_date=PREV, flight_no="TV1234", registration="B-323J", icao_hex="781B77",
                source="airline_tv", model_source="tar1090", actual_aircraft="A19N", status="landed")
    raw = json.dumps([data]).encode()
    (files / (PREV + ".json")).write_bytes(raw)
    with get_conn(db) as c:
        assert upsert_flight_record(c, data) == "inserted"
        original_id = c.execute("SELECT id FROM flight_records").fetchone()[0]
        c.execute("INSERT INTO snapshot_checkpoints VALUES (?,?,1,1)",
                  (PREV, "4:" + hashlib.sha256(raw).hexdigest()))
    result = run(snapshots)
    assert result["updated"] == 1 and not result["cached_days"]
    with get_conn(db) as c:
        restored = c.execute("SELECT id, actual_aircraft, registration FROM flight_records WHERE flight_date=?",
                             (PREV,)).fetchone()
        assert tuple(restored) == (original_id, "A319", "B-323J")
        assert json.loads(c.execute("SELECT * FROM flight_record_history").fetchone()[2])["actual_aircraft"] == "A19N"
        assert c.execute("SELECT aircraft_icao FROM aircraft_fleet WHERE registration='B-323J'").fetchone()[0] == "A319"
    second = run(snapshots)
    assert second["cached_days"] == 2 and not second["updated"]


def test_imported_radar_copy_and_firsthand_direct_fix_form_one_leg(snapshots):
    import hashlib
    from backend.flight_legs import visible_rows

    db, files = snapshots
    blank = dict(ROW, flight_no="FY6896", callsign="FFM6896", flight_date=DAY,
                 origin="", destination="", actual_aircraft="B738", registration="9M-MLG",
                 icao_hex="750236", source="adsb_fi", captured_at=DAY+"T19:57:38+08:00")
    path = files / (DAY+".json")
    path.write_text(json.dumps([blank]), encoding="utf8")
    run(snapshots)
    with get_conn(db) as c:
        upsert_flight_record(c, dict(blank, origin="KUL", destination="JHB", status="active",
                                     notes="四源雷达捕获[adsb_fi] (高度 14000 ft)"))
        ids = {r[0] for r in c.execute("SELECT id FROM flight_records WHERE flight_date=?", (DAY,))}
        assert len(ids) == 2
        c.execute("INSERT OR REPLACE INTO snapshot_checkpoints VALUES (?,?,1,1)",
                  (DAY, "6:" + hashlib.sha256(path.read_bytes()).hexdigest()))
    pub = Publisher()
    run(snapshots, pub)
    assert "cloud_data/flights/"+DAY+".json" in pub.paths
    after = path.read_bytes()
    row, = json.loads(after)
    assert (row["origin"], row["destination"], row["status"]) == ("KUL", "JHB", "active")
    assert row["prior_observations"] == [blank]
    assert list(visible_rows([blank, row], DAY)) == [row]
    for _ in range(2):
        assert not run(snapshots)["pushed_added"]
        assert after == path.read_bytes()
    with get_conn(db) as c:
        assert ids == {r[0] for r in c.execute("SELECT id FROM flight_records WHERE flight_date=?", (DAY,))}
        assert c.execute("SELECT COUNT(*) FROM flight_observations WHERE flight_date=?", (DAY,)).fetchone()[0] == 1


@pytest.mark.parametrize("conflict", ["stop", "pending", "partial", "type", "call", "source",
                                       "tail", "hex", "no_hex", "not_local", "no_callsign", "other_leg"])
def test_radar_copy_cannot_promote_a_conflicting_or_indirect_route(snapshots, conflict):
    db, files = snapshots
    cloud = dict(ROW, flight_date=DAY, callsign="UEA2715", icao_hex="780123", origin="", destination="")
    local = dict(cloud, origin="CTU", destination="KGT", status="active", notes="四源雷达捕获[adsb_lol]")
    change = {"pending": dict(status="route_pending"), "partial": dict(destination="LXA"),
              "type": dict(actual_aircraft="A321"), "call": dict(callsign="UEA2716"),
              "source": dict(source="adsb_fi"), "tail": dict(registration="B-1235"),
              "hex": dict(icao_hex="780456"), "no_hex": dict(icao_hex=""), "no_callsign": dict(callsign="")}
    cloud.update(change.get(conflict, {}))
    if conflict == "not_local":
        local["notes"] = "GitHub"
    path = files / (DAY+".json")
    remote = [cloud]
    if conflict == "other_leg":
        remote.append(dict(cloud, origin="LXA", destination="CTU"))
    raw = json.dumps(remote).encode()
    path.write_bytes(raw)
    with get_conn(db) as c:
        upsert_aircraft_fleet(c, local)
        upsert_flight_record(c, local)
        upsert_flight_record(c, dict(local, origin="", destination="", notes="GitHub"))
        if conflict == "stop":
            upsert_flight_record(c, dict(local, origin="KGT", destination="LXA"))
    assert sync._export_local_real_flights_to_cloud_files(30, db, files, automatic=True) == (0, [])
    assert path.read_bytes() == raw


def test_skip_both_directions_only_for_unchanged_files_and_sqlite(snapshots, monkeypatch):
    db, files = snapshots
    publisher = Publisher()
    assert run(snapshots, publisher)["inserted"] == 2
    assert not publisher.paths
    with monkeypatch.context() as guard:
        guard.setattr(sync, "read_rows", lambda *a: pytest.fail("unchanged day was parsed"))
        result = run(snapshots)
        assert result["cached_days"] == result["files_read"] == result["skipped"] == 2
        assert not result["updated"] and not result["inserted"]
    current = files/(DAY+".json")
    old = current.stat()
    current.write_bytes(current.read_bytes().replace(b"B-1234", b"B-5678"))
    import os
    os.utime(current, ns=(old.st_atime_ns, old.st_mtime_ns))
    changed = run(snapshots)
    assert changed["cached_days"] == changed["updated"] == 1
    with get_conn(db) as c:
        assert c.execute("SELECT registration FROM flight_records WHERE flight_date=?", (DAY,)).fetchone()[0] == "B-5678"
        c.execute("DELETE FROM flight_records WHERE flight_date=?", (PREV,))
    assert run(snapshots)["inserted"] == 1
    with get_conn(db) as c:
        c.execute("UPDATE flight_records SET flight_date=?,flight_no='EU2716' WHERE flight_date=?", (PREV, DAY))
        assert not c.execute("SELECT 1 FROM snapshot_checkpoints").fetchall()
    assert run(snapshots, publisher)["pushed_added"] == 1
    assert publisher.paths and json.loads(current.read_bytes())[0]["registration"] == "B-5678"


def test_interruption_resumes_at_failed_day_without_marking_exported(snapshots, monkeypatch):
    db, files = snapshots
    actual = sync.upsert_flight_record
    def interrupt(c, row):
        result = actual(c, row)
        if row["flight_date"] == DAY:
            raise RuntimeError("interrupted")
        return result
    with monkeypatch.context() as guard:
        guard.setattr(sync, "upsert_flight_record", interrupt)
        with pytest.raises(RuntimeError, match="interrupted"):
            run(snapshots)
    with get_conn(db) as c:
        assert [tuple(r) for r in c.execute("SELECT flight_date,exported FROM snapshot_checkpoints")] == [(PREV, 0)]
        assert [r[0] for r in c.execute("SELECT flight_date FROM flight_records")] == [PREV]
    assert run(snapshots)["cached_days"] == 1
    assert run(snapshots)["cached_days"] == 2
    (files/(DAY+".json")).write_text("{}", encoding="utf8")
    with pytest.raises(SyncError):
        run(snapshots)


def test_missing_file_and_local_only_records_recover_with_warm_cache(snapshots):
    db, files = snapshots
    run(snapshots)
    vanished = files/(PREV+".json")
    vanished.rename(files/"backup")
    with get_conn(db) as c:
        upsert_flight_record(c, dict(ROW, flight_no="EU2716", flight_date=DAY, status="active"))
        upsert_flight_record(c, dict(ROW, flight_no="EU9999", flight_date=DAY, source="manual_import"))
    result = run(snapshots)
    assert result["pushed_added"] == 2 and vanished.exists()
    assert {r["flight_no"] for r in json.loads((files/(DAY+".json")).read_bytes())} == {"EU2715", "EU2716"}
    replay = run(snapshots)
    assert not replay["pushed_added"] and not replay["updated"]
    with get_conn(db) as c:
        assert c.execute("SELECT status FROM flight_records WHERE flight_no='EU2716'").fetchone()[0] == "active"


def test_export_failure_and_concurrent_edit_never_certify_stale_day(snapshots):
    db, files = snapshots
    class Interrupted(Publisher):
        def publish(self, paths):
            raise SyncError("offline")
    with pytest.raises(SyncError):
        run(snapshots, Interrupted())
    with get_conn(db) as c:
        assert c.execute("SELECT sum(exported) FROM snapshot_checkpoints").fetchone()[0] == 0
    class Concurrent(Publisher):
        def publish(self, paths):
            with get_conn(db) as c:
                upsert_flight_record(c, dict(ROW, flight_date=PREV, flight_no="EU2131"))
            return False
    assert run(snapshots, Concurrent())["cached_days"] == 2
    assert run(snapshots)["pushed_added"] == 1
    assert any(r["flight_no"] == "EU2131" for r in json.loads((files/(PREV+".json")).read_bytes()))
