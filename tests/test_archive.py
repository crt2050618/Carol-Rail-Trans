import gzip
import io
import json
import tarfile

import archive_collect as a


def test_sparse_low_fixes_must_be_bracketed_in_the_same_short_callsign_window():
    index = a.VrsBulkRouteIndex()
    index.routes = {"HXA2613": ("BAV", "XIL", "TNA")}
    index.positions = {"BAV": (40.56, 110, 3400), "XIL": (44, 116, 3300), "TNA": (37, 117, 80)}
    def fix(t, here, alt, rate, name="HXA2613"):
        lat, lon, _ = index.positions[here]
        return [t, lat, lon, alt, 190, 0, 0, rate, {"flight": name} if name else None]
    points = [fix(0, "BAV", 6400, 0), fix(15, "BAV", 6500, 600, ""),
              fix(30, "BAV", 6600, 0), fix(3600, "XIL", 4400, -420)]
    def hits(items):
        data = dict(icao="780001", t="CRJ9", r="B-1234", timestamp=1797724800, trace=items)
        return list(a.trace_hits(data, index.lookup, set(index.positions)))
    segment, = hits(points)
    assert (segment["origin"], segment["destination"], segment["source"]) == ("BAV", "XIL", "adsb_trace")
    for end in [fix(30, "BAV", 6600, 0, "HXA2614"), fix(91, "BAV", 6600, 0),
                fix(30, "BAV", "ground", 0), fix(12, "BAV", 6600, 0)]:
        assert all(not row["origin"] for row in hits([*points[:2], end, points[3]]))


def test_archive_keeps_spaced_named_sightings_for_a_regional_stopover_only():
    index = a.VrsBulkRouteIndex()
    index.routes = {"HXA2719": ("CKG", "CIH", "TSN"), "HXA2722": ("CKG", "TSN")}
    t = 1797724800
    def hits(cs, tail):
        data = dict(icao="780001", t="CRJ9", r=tail, timestamp=t,
                    trace=[[n, 36, 109, 26000, 410, 60, 0, 0, {"flight":cs, "nic":8, "type":"adsb_icao"} if n != 620 else None]
                           for n in (1, 5, 580, 620, 635, 3600)])
        for n, flag, nic, mode in ((1000, 1, 9, "adsb_icao"), (1300, 0, 3, "adsb_icao"), (1700, 0, 8, "mlat")):
            data["trace"].append([n, 36, 109, 26000, 410, 60, flag, 0, {"flight":cs, "nic":nic, "type":mode}])
        data["trace"].sort()
        row, = a.trace_hits(data, index.lookup, {"CKG", "TSN"})
        return row
    pending = hits("HXA2719", "B-1234")
    assert pending["status"] == a.PENDING
    assert pending["radar_times"] == [[t + n, "adsb_lol"] for n in (580, 635, 3600)]
    assert "radar_times" not in hits("HXA2719", "N12345")
    assert "radar_times" not in hits("HXA2722", "B-1234")


def test_archive_complements_live_timed_sightings_but_never_blends_another_tail():
    index = a.VrsBulkRouteIndex()
    index.routes = {"TBA1234": ("LXA", "XNN", "XIY")}
    data = dict(icao="780001", t="A319", r="B-1234", timestamp=1797724800,
                trace=[[t, 35, 101, 28000, 430, 0, 0, 0, {"flight": "TBA1234"}]
                       for t in (1, 8, 7200)])
    row, = a.trace_hits(data, index.lookup, {"LXA"})
    assert row["radar_times"] == [[1797732000, "adsb_lol"]]
    live = dict(row, captured_at="2026-12-20T13:23:00+08:00", source="adsb_fi", radar_times=[])
    day = row["flight_date"]
    merged, = a.merge([live], [row], day)
    assert merged["radar_times"] == [[1797724801, "adsb_lol"], [1797732000, "adsb_lol"]]
    assert a.merge([merged], [row], day) == [merged]
    assert a.merge([live], [dict(row, registration="B-123A")], day) == [live]


def test_stream_merge_and_coverage():
    trace = dict(icao="780001", r="B-1000", t="A333", timestamp=1797724800,
                 trace=[[0, 1, 1, "ground", 0, 0, 0, 0, {"flight": "CCA102"}],
                        [10, 1, 1, 1000, 200, 0, 0, 0, {"flight": "CCA101 "}],
                        [11, 1, 1, 1500, 220, 0, 0, 0, {"flight": "CCA101"}]])
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as t:
        data = gzip.compress(json.dumps(trace).encode())
        m = tarfile.TarInfo("./traces/01/trace_full_780001.json")
        m.size = len(data)
        t.addfile(m, io.BytesIO(data))
    stream.seek(0)
    rows = a.read_archive(stream, lambda cs: ("PEK", "HKG"), {"PEK"})
    assert len(rows) == 1 and rows[0]["flight_no"] == "CA101"
    day = "2026-12-20"
    assert a.merge(rows, rows, day) == rows
    assert not a.merge([], rows, "2026-12-19")
    group = dict(date=day, arrival=True, list=[
        dict(origin=["PEK"], status=status, flight=[{"no": code}, {"no": "CX 999"}])
        for status, code in [("At gate 12:00", "CA 101"), ("Cancelled", "CA 102")]])
    ref = a.hk_keys([group], day, True, {"PEK"})
    assert ref == {("CA101", "PEK", "HKG")}
    stats = a.report(day, [], rows, {"PEK"}, ref)
    assert stats["hkg_after"] == stats["hkg_total"] == 1 and not stats["hkg_before"]


def test_tpe_completed_only():
    import csv
    from airport_feed import completed, fill
    text = io.StringIO()
    writer = csv.writer(text)
    header = [""] * 20
    header[6], header[14] = "表訂日期", "機型"
    writer.writerow(header)
    day = "2026-12-20"
    for status, airport, model in [("To Gate", "PEK", "A330-243"), ("", "PEK", "A330-243"),
                                    ("To Gate", "NRT", "A330-243"), ("To Gate", "PEK", "")]:
        row = [""] * 20
        row[1], row[2], row[4], row[6] = "A", "CA", " 195", day
        row[10], row[14], row[19] = airport, model, status
        writer.writerow(row)
    rows = completed(text.getvalue(), day, {"PEK"}, a.datetime.now(a.BJT))
    assert len(rows) == 1 and rows[0]["actual_aircraft"] == "A332"
    assert rows[0]["source"] == "airport_tpe" and rows[0]["origin"] == "PEK"
    snapshot = {}
    assert fill(snapshot, rows) == 1
    assert fill(snapshot, rows) == 0
