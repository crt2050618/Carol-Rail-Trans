import gzip
import io
import json
import tarfile

import archive_collect as a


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
