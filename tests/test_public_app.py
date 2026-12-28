import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from build_pages import BJT, build_pages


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
    assert "./js/snapshots.js?v=2" in shell
    assert all(not x.startswith(("./data/", "./api/", "./download/")) for x in shell)
    day_list = json.loads((output / "data/preview.json").read_text("utf8"))["days"]
    assert len(day_list) == 7 and day_list[-1] == [day, "A359"]
    assert not list(output.rglob("*.p12"))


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
        sources.update({str(len(records)+int(i)): source for i, source in part["leg_sources"].items()})
        records.extend(part["records"])
    assert {**manifest, "records": records, "leg_sources": sources} == full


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
