"""CZ layout metadata must never assign an aircraft to an anonymous flight."""
from datetime import datetime, timedelta

import pytest

from backend import cz_context as cc
from backend import movement_history as mh
import western_feed as w


NOW = datetime(2026, 12, 31, 13, tzinfo=w.BJT)
DAY = "2026-12-28"
TARGET = ("CZ6823", "URC", "KHG", DAY+"T23:00:00+08:00", DAY+"T23:15:00+08:00",
          "2026-12-29T00:55:00+08:00", "736")
PENDING = {"CZ6823": [mh.compact(DAY, TARGET[:6])]}
KEY = "CZ6823/2026-12-28/URC/KHG"


def sample(i, model="B38M", shift=0):
    day = str(NOW.date() - timedelta(days=1 + i % 5 + shift))
    return (f"CZ{7100+i}", "KHG", "URC", day+"T06:45:00+08:00",
            day+"T07:01:00+08:00", day+"T08:58:00+08:00", "736",
            f"B-{1000+i%9}", model, f"78{i%9:04d}", day+"T07:50:00+08:00", "adsb_lol")


def save(root, rows):
    for day in {row[3][:10] for row in rows}:
        cc.write(root / cc.FOLDER, day, {row for row in rows if row[3][:10] == day})


def test_same_code_is_only_a_comparison_for_exact_pending_movements(tmp_path):
    rows = [sample(i) for i in range(25)]
    save(tmp_path, [TARGET, *rows])
    assert cc.context([tmp_path, tmp_path], PENDING, str(NOW.date())) == {KEY: ["736", "B38M", 25, 9]}
    assert not cc.context([tmp_path], PENDING, DAY)  # later dates cannot leak
    assert not cc.context([tmp_path], {}, str(NOW.date()))
    wrong = {"CZ6823": [[DAY, "URC", "KHG", "23:15", "00:54(+1)"]]}
    assert not cc.context([tmp_path], wrong, str(NOW.date()))
    assert not cc.context([tmp_path], {"CZ6824": PENDING["CZ6823"]}, str(NOW.date()))
    assert not cc.context([tmp_path], {"TV6823": PENDING["CZ6823"]}, str(NOW.date()))
    assert not (tmp_path / "flights").exists()


@pytest.mark.parametrize("problem", ["few", "old", "mixed", "conflict", "duplicate", "bad", "hex", "few_tails"])
def test_insufficient_or_conflicting_samples_never_surface(tmp_path, problem):
    rows = [sample(i, shift=14 if problem == "old" else 0) for i in range(25)]
    if problem == "few":
        rows.pop()
    if problem == "mixed":
        rows.append(sample(26, model="B738"))
    if problem == "duplicate":
        rows[-1] = rows[0]
    if problem == "hex":
        rows[-1] = (*rows[-1][:9], "780005", *rows[-1][10:])
    if problem == "few_tails":
        rows = [(*r[:7], *rows[i%5][7:10], *r[10:]) for i, r in enumerate(rows)]
    save(tmp_path, [TARGET, *rows])
    second = tmp_path / "mirror"
    if problem == "conflict":
        save(second, [(*TARGET[:6], "73P")])
    if problem == "bad":
        (tmp_path / cc.FOLDER / (DAY+".json")).write_text("{")
    assert cc.context([tmp_path, second], PENDING, str(NOW.date())) == {}


def test_join_only_registered_inflight_reports_and_repeat_safely(tmp_path):
    directory = tmp_path / cc.FOLDER
    file = directory / (DAY+".json")
    signal = dict(flight_no=TARGET[0], origin="URC", destination="KHG", status="landed",
                  source="airline_cz", flight_date=DAY, dep_date_actual=DAY, dep_time_actual="23:15",
                  arr_date_actual="2026-12-29", arr_time_actual="00:55", registration_source="adsb_fi",
                  registration="B-1001", icao_hex="780001", actual_aircraft="B38M", model_source="tar1090",
                  radar_captured_at="2026-12-28T16:00:01+00:00")
    cc.store(directory, [None, [], TARGET], [
        dict(signal, registration_source="demo"), dict(signal, radar_captured_at=TARGET[4]),
        dict(signal, flight_no="CZ6824"), dict(signal, status="scheduled"),
        dict(signal, dep_time_actual="23:14"), dict(signal, origin="AKU"),
        dict(signal, source="manual_import"), dict(signal, model_source="airline_cz")], NOW)
    assert cc.decode(file.read_bytes(), DAY) == {TARGET}
    cc.store(directory, [], [signal], NOW)
    anchored = (*TARGET, "B-1001", "B38M", "780001", signal["radar_captured_at"], "adsb_fi")
    original = file.read_bytes()
    assert cc.decode(original, DAY) == {TARGET, anchored}
    cc.store(directory, [TARGET], [signal], NOW)
    assert original == file.read_bytes()
    assert not cc.context([tmp_path], PENDING, str(NOW.date()))
    file.write_bytes(b"{}")
    with pytest.raises(ValueError):
        cc.store(directory, [TARGET], [], NOW)
    assert file.read_bytes() == b"{}"


def test_reject_codeshares_plans_and_unaccepted_legs():
    item = dict(fltNr="CZ6823", ocFltNr="CZ6823", fltSts="ONN", actDepArp="URC",
                depArp="URC", actArvArp="KHG", arvArp="KHG", schDepDt=DAY+" 23:00",
                actDepDt=DAY+" 23:15", actArvDt="2026-12-29 00:55", smplAcfleet="736")
    rows = [None, item, dict(item, smplAcfleet="32N"), dict(item, actArvDt=None),
            dict(item, smplAcfleet="73P", ocFltNr="CZ6801"), dict(item, smplAcfleet=[])]
    legs = w.parse("airline_cz", rows, "URCKHG", DAY, {"URC","KHG"}, NOW)
    assert w.fleet_codes(rows, legs) == [TARGET]
    assert w.fleet_codes(rows, []) == []
    assert w.identify(legs[0], {}, {}, NOW) is None
