import json
from datetime import datetime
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
    assert "./js/snapshots.js?v=1" in shell
    assert all(not x.startswith(("./data/", "./api/", "./download/")) for x in shell)
    day_list = json.loads((output / "data/preview.json").read_text("utf8"))["days"]
    assert len(day_list) == 7 and day_list[-1] == [day, "A359"]
    assert not list(output.rglob("*.p12"))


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
