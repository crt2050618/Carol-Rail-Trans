import gzip
import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from build_pages import BJT, _daily_columns, build_pages


def _sample_build(stage, _flights):
    (stage / ".nojekyll").touch()
    (stage / "version").write_text("new")
    return {}


@pytest.mark.parametrize("winerror", [5, 32, 33])
def test_snapshot_retries_transient_windows_locks(tmp_path, monkeypatch, winerror):
    import build_pages as pages
    out = tmp_path / "snapshot"
    out.mkdir()
    _sample_build(out, None)
    (out / "version").write_text("old")
    original, locks, pauses = Path.rename, set(), []

    def rename(source, target):
        if source.name in ("snapshot", "new") and source.name not in locks:
            locks.add(source.name)
            exc = PermissionError("temporarily in use")
            exc.winerror = winerror
            raise exc
        return original(source, target)

    monkeypatch.setattr(pages, "_assemble_pages", _sample_build)
    monkeypatch.setattr(pages, "sleep", pauses.append)
    monkeypatch.setattr(Path, "rename", rename)
    build_pages(out, tmp_path / "flights")
    assert (out / "version").read_text() == "new"
    assert len(pauses) == 2 and all(t > 0 for t in pauses)
    assert not list(tmp_path.glob(".aeropattern-*"))


@pytest.mark.parametrize("recovery_locked", [False, True])
def test_snapshot_retains_previous_site_when_publish_fails(tmp_path, monkeypatch, recovery_locked):
    import build_pages as pages
    out = tmp_path / "snapshot"
    out.mkdir()
    (out / ".nojekyll").touch()
    (out / "version").write_text("old")
    original, pauses = Path.rename, []

    def rename(source, target):
        if source.name == "new" or recovery_locked and source.name == "previous":
            exc = PermissionError("locked")
            exc.winerror = 5
            raise exc
        return original(source, target)

    monkeypatch.setattr(pages, "_assemble_pages", _sample_build)
    monkeypatch.setattr(pages, "sleep", pauses.append)
    monkeypatch.setattr(Path, "rename", rename)
    with pytest.raises(OSError) as error:
        build_pages(out, tmp_path / "flights")
    assert 0 < len(pauses) < 20
    if recovery_locked:
        previous, = tmp_path.glob(".aeropattern-*/previous")
        assert str(previous) in str(error.value)
        assert (previous / "version").read_text() == "old"
    else:
        assert (out / "version").read_text() == "old"
        assert not list(tmp_path.glob(".aeropattern-*"))


def test_snapshot_restores_site_after_interruption(tmp_path, monkeypatch):
    import build_pages as pages
    out = tmp_path / "snapshot"
    out.mkdir()
    (out / ".nojekyll").touch()
    (out / "version").write_text("old")
    original = Path.rename

    def rename(source, target):
        if source.name == "new":
            raise KeyboardInterrupt()
        return original(source, target)

    monkeypatch.setattr(pages, "_assemble_pages", _sample_build)
    monkeypatch.setattr(Path, "rename", rename)
    with pytest.raises(KeyboardInterrupt):
        build_pages(out, tmp_path / "flights")
    assert (out / "version").read_text() == "old"
    assert not list(tmp_path.glob(".aeropattern-*"))


def test_snapshot_does_not_retry_unrelated_errors(tmp_path, monkeypatch):
    import build_pages as pages
    pauses = []
    monkeypatch.setattr(pages, "sleep", pauses.append)
    with pytest.raises(FileNotFoundError):
        pages._rename_snapshot(tmp_path / "missing", tmp_path / "output")
    assert not pauses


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
    index = (output / "index.html").read_text("utf8")
    for asset in ("js/snapshots.js", "js/pages_app.js", "js/flight-store.js",
                  "js/flight-view.js", "css/flight-view.css", "vendor/echarts.min.js"):
        version = hashlib.sha256((output / asset).read_bytes()).hexdigest()[:16]
        url = f"./{asset}?v={version}"
        assert url in shell and f'"{url}"' in index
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


def test_ratings_in_first_flight_are_the_exact_precomputed_scores(tmp_path):
    from build_pages import _write_daily_updates
    day = "2026-12-20"
    names = ["CA1519", "CCA1519", "9I001", "FIN7PA", "STA601", "G54445"]
    records = [[fn, day, "PEK", "SHA", "A319", "", fn[:2], 0] for fn in names]
    ratings = {fn + "|PEK|SHA": {7: [86, "B", i], 10: [94, "A", i]} for i, fn in enumerate(names[:-1])}
    _write_daily_updates(tmp_path, dict(records=records, leg_sources={}, ratings=ratings))
    start = json.loads((tmp_path / "start.json").read_bytes())
    main = json.loads((tmp_path / "index.json").read_bytes())
    hashes = start.pop("rating_groups")
    merged = {}
    for label, sha in hashes.items():
        raw = (tmp_path / "ratings" / (label + ".json")).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == sha
        rows = json.loads(gzip.decompress((tmp_path / "flights" / (label + ".json.gz")).read_bytes()))
        group = json.loads(raw)
        assert not merged.keys() & group.keys()
        assert set(group) == {row[0] + "|PEK|SHA" for row in rows if row[0] in names[:-1]}
        merged.update(group)
    assert hashes.keys() == main["flight_groups"].keys()
    raw = (tmp_path / "ratings.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == start.pop("ratings_sha256")
    assert merged == json.loads(raw) == main.pop("ratings")
    assert start == main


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
