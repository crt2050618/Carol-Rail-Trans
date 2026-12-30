"""Repeatable crash, cache invalidation and export checks without network access."""
import json
from datetime import date, timedelta

import pytest

from backend.database import get_conn, init_db, upsert_flight_record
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
