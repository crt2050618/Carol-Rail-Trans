import json

from backend.database import get_conn, init_db, upsert_flight_record
from backend.flight_dedupe import deduplicate
from backend.services.cloud_git import save_rows
from dedupe_flights import repair_cloud, repair_db

ROW = dict(flight_date="2026-12-20", flight_no="CI036", origin="TPE", destination="KHH",
           source="adsb_lol", registration="B-1234", actual_aircraft="A320")


def test_leg_boundaries_and_priority():
    other = dict(ROW, flight_no="CI36", registration="B-5678", source="manual_import")
    rows = [ROW, other, dict(other, flight_date="2026-12-21"), dict(other, destination="PEK"),
            dict(other, origin="KHH", destination="TPE"), dict(other, flight_no="CI36A"),
            dict(ROW, origin=""), dict(other, origin="")]
    result = deduplicate(rows)
    assert result == [other, *rows[2:]]
    assert deduplicate(result) == result
    assert len(deduplicate([dict(ROW, flight_no=n) for n in ("CEB5057", "5J5057")])) == 1


def test_repair_and_replay(tmp_path):
    path = tmp_path / "test.db"
    init_db(path)
    alias = dict(ROW, flight_no="CI36", origin="SHA")
    with get_conn(path) as conn:
        for row in (ROW, alias):
            upsert_flight_record(conn, row)
        conn.execute("UPDATE flight_records SET origin='TPE'")
    expected = {ROW["flight_date"]: 1}
    backup = tmp_path / "backup"
    assert repair_db(path) == repair_db(path, backup) == expected
    assert repair_db(backup / "before.db") == expected
    with get_conn(path) as conn:
        assert upsert_flight_record(conn, ROW) == "updated"
        assert conn.execute("SELECT flight_no FROM flight_records").fetchall()[0][0] == "CI36"
    assert not repair_db(path)
    directory = tmp_path / "flights"
    directory.mkdir()
    snapshot = directory / "2026-12-20.json"
    rows = [ROW, dict(ROW, flight_no="CI36")]
    snapshot.write_text(json.dumps(rows))
    assert repair_cloud(directory) == repair_cloud(directory, backup) == expected
    assert json.loads((backup / snapshot.name).read_bytes()) == rows
    assert json.loads((tmp_path / "latest_status.json").read_bytes())["today_total_flights"] == 1
    save_rows(snapshot, rows)
    assert len(json.loads(snapshot.read_bytes())) == 1
    assert not repair_cloud(directory)
