import gzip
import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from build_pages import BJT, _daily_columns, build_pages


def test_public_data_and_cache_boundaries(tmp_path):
    day = datetime.now(BJT).date().isoformat()
    flights = tmp_path / "archive"
    flights.mkdir()
    output = tmp_path / "snapshot"
    path = flights / (day + ".json")
    rows = [dict(flight_no="CA1519", origin="PEK", destination="SHA", actual_aircraft="A359",
                 source="adsb_lol", flight_date=day)]
    before = json.dumps(rows).encode()
    path.write_bytes(before)
    build_pages(output, flights)
    assert path.read_bytes() == before
    worker = (output / "sw.js").read_text("utf8")
    assert "SHELL_VERSION" not in worker
    shell = json.loads(worker.split("const shell = ")[1].split(";")[0])
    assert "./js/snapshots.js?v=5" in shell
    assert "./js/pages_app.js?v=flight3" in shell
    assert "./js/flight-store.js?v=1" in shell
    assert all(not x.startswith(("./data/", "./api/", "./download/")) for x in shell)
    day_list = json.loads((output / "data/preview.json").read_text("utf8"))["days"]
    assert len(day_list) == 7 and day_list[-1] == [day, "A359"]
    assert not list(output.rglob("*.p12"))


def test_registration_matches_sqlite_without_editing_raw_snapshots(tmp_path):
    day = datetime.now(BJT).date().isoformat()
    flights, out = tmp_path / "flights", tmp_path / "public"
    flights.mkdir()
    rows = [dict(flight_no=f"GJ880{i}", origin="HGH", destination="SZX",
                 actual_aircraft="A21N", flight_date=day, registration=reg, source="adsb_lol")
            for i, reg in enumerate(("B32JX", "B-32JX", "B18112", "ZK-SDD", "N123AB", ""))]
    path = flights / (day + ".json")
    original = json.dumps(rows).encode()
    path.write_bytes(original)
    build_pages(out, flights)
    for filename in ("bundle.json", f"days/{day}.json"):
        output = json.loads((out / "data" / filename).read_bytes())
        assert [r[5] for r in output["records"]] == ["B-32JX","B-32JX","B-18112","ZK-SDD","N123AB",""]
    assert path.read_bytes() == original


def test_airborne_provenance_survives_source_changes(tmp_path):
    day = datetime.now(BJT).date().isoformat()
    archive, out = tmp_path / "flights", tmp_path / "public"
    archive.mkdir()
    reports = ["adsb_lol", "adsb_fi", "airplanes_live", "opensky"]
    rows = [dict(flight_no=f"OG36{i}", origin="PMR", destination="NSN", actual_aircraft="JS32",
                 registration="ZK-ECJ", source=source, capture_method="global", status="observed",
                 flight_date=day) for i, source in enumerate(reports)]
    (archive / (day + ".json")).write_text(json.dumps(rows), encoding="utf-8")
    build_pages(out, archive)
    part = json.loads((out / "data/days" / (day + ".json")).read_bytes())
    assert part["leg_sources"] == {str(i): s for i, s in enumerate(reports)}


def test_daily_updates_rebuild_identical_records_and_provenance(tmp_path):
    archive = tmp_path / "input"
    archive.mkdir()
    today = datetime.now(BJT).date()
    for offset in (1, 0):
        day = (today - timedelta(days=offset)).isoformat()
        rows = [dict(flight_no=fn, flight_date=day, origin="CTU", destination="LZY",
                     actual_aircraft="A319", source=source)
                for fn, source in [("3U8621", "adsb_lol"), ("CA4423", "airport_ctu")]]
        (archive / (day + ".json")).write_text(json.dumps(rows), encoding="utf8")
    site = tmp_path / "public"
    build_pages(site, archive)
    root = site / "data"
    health = json.loads((root / "health.json").read_bytes())
    manifest = json.loads((root / "index.json").read_bytes())
    full = json.loads((root / "bundle.json").read_bytes())
    assert health["daily_version"] == 1
    assert health["generated_at_bjt"] == manifest["generated_at_bjt"] == full["generated_at_bjt"]
    records, sources = [], {}
    for item in manifest.pop("days"):
        raw = (root / "days" / (item["day"] + ".json")).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == item["sha256"]
        part = json.loads(raw)
        assert len(part["records"]) == item["count"] == 2
        columns = json.loads((root / "days" / (item["day"] + ".cols.json")).read_bytes())
        assert item["columns"] == 1
        previous = 0
        recovered = {"records": [], "leg_sources": {}}
        for pos, (fn, origin, dest, model, tail, airline, wide, source) in enumerate(zip(*columns)):
            if isinstance(fn, int):
                previous += fn
                fn = airline + str(previous)
            recovered["records"].append([fn, item["day"], origin, dest, model, tail, airline, wide])
            if source:
                recovered["leg_sources"][str(pos)] = source
        assert recovered == part
        sources.update({str(len(records)+int(i)): source for i, source in part["leg_sources"].items()})
        records.extend(part["records"])
    recovered = []
    for group, (count, sha) in manifest.pop("flight_groups").items():
        raw = gzip.decompress((root / "flights" / (group + ".json.gz")).read_bytes())
        assert hashlib.sha256(raw).hexdigest() == sha
        entries = json.loads(raw)
        assert len(entries) == count
        assert all(group == f"{int(row[0][2:]) % 256:02x}" for row in entries)
        recovered.extend(entries)
    assert sorted(recovered) == sorted(row + [sources.get(str(i), "")] for i, row in enumerate(records))
    assert {**manifest, "records": records, "leg_sources": sources} == full


def test_column_transport_keeps_operating_prefixes_and_uncertain_routes():
    labels = [("CA1519", "CA"), ("9I001", "9I"), ("CA1519", "CA"), ("STA601", "STA"),
              ("9I53A", "9I"), ("TBA907", "TV"), ("8L99", "8L"), ("1234", "")]
    rows = [[fn, "2026-12-20", "", "", "AT76", "VT-FIB", op, 0] for fn, op in labels]
    columns = _daily_columns(rows, {2: "airport_ctu", 4: "adsb_trace"})
    assert columns[0] == [1519, "9I001", 0, -918, "9I53A", "TBA907", -502, "1234"]
    assert columns[1] == columns[2] == [""] * len(rows)
    assert columns[-1] == ["", "", "airport_ctu", "", "adsb_trace", "", "", ""]


@pytest.mark.parametrize("text", ["{", "[]", "[null]"])
def test_incomplete_bundle_stops_deployment(tmp_path, text):
    day = datetime.now(BJT).date().isoformat()
    archive = tmp_path / "archive"
    archive.mkdir()
    path = archive / (day + ".json")
    output = tmp_path / "output"
    output.mkdir()
    (output / ".nojekyll").touch()
    (output / "index.html").write_text("previous")
    path.write_text(text)
    with pytest.raises(ValueError):
        build_pages(output, archive)
    assert (output / "index.html").read_text() == "previous"
    assert path.read_text() == text
