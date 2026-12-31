"""Keep the final same-day lookups inside the existing per-airline request limit."""
import asyncio
from datetime import datetime, timedelta

import pytest

from backend import movement_history as history
import western_feed as feed
import western_watch as watch


NOW = datetime(2027, 1, 1, 18, 35, tzinfo=feed.BJT)
DAY = str(NOW.date())
CZ, TV = "airline_cz", "airline_tv"
CZ_ROW = dict(fltNr="CZ6868", ocFltNr="CZ6868", depArp="AKU", arvArp="URC",
              fltSts="AIR", actDepArp="AKU", schDepDt=DAY + " 17:15",
              actDepDt=DAY + " 17:43", latestArvDt=DAY + " 19:01")
TV_ROW = dict(FlightNumber="TV9819", DepartureAirport={"LocationCode": "CTU"},
              ArrivalAirport={"LocationCode": "LXA"},
              DepartureDateTime={"Scheduled": DAY + " 16:15", "Actual": DAY + " 16:32"},
              ArrivalDateTime={"Estimated": DAY + " 19:10"})


def plan(source=TV):
    return dict(source=source, day=DAY, used=140, checked=[], late=[], failed=[], received=0,
                pending=[[1110, "CTULXA"], [1190, "LXACTU"]],
                revisits="BPXCTU RKZCKG LXALZO LXACTU CTULXA GYSLXA CKGLXA LXAYBP".split())


def test_reserve_only_possible_final_visits_and_release_unused_slots():
    q = plan()
    assert watch.history_room(q, NOW.replace(hour=15)) == 2
    assert watch.history_room(q, NOW.replace(hour=16)) == 0
    assert watch.history_room(q, NOW.replace(hour=22, minute=50)) == 0
    assert watch.history_room(q, NOW.replace(hour=22, minute=51)) == 2
    assert watch.history_room(dict(q, source="airline_3u", used=284), NOW) == 2
    assert watch.history_room(q, NOW + timedelta(days=1)) == 2
    q["pending"].append([1380, "CTULXA"])
    q["used"] -= 1
    assert watch.history_room(q, NOW) == 1
    q["revisits"][0] = "LXACTU"
    assert watch.history_room(q, NOW) == 2


@pytest.mark.parametrize("invalid", [
    dict(fltSts="CNL"), dict(actDepDt=""), dict(actArvDt=DAY + " 18:05"),
    dict(actDepArp="KHG"), dict(actArvArp="KHG"), dict(ocFltNr="CZ6811"),
    dict(transArp="KHG"), dict(schDepDt="2026-12-31 17:00"), dict(actDepDt=DAY + " 19:00"),
    dict(latestArvDt=DAY + " 17:10"), dict(latestArvDt=DAY + " 18:59+08:00"),
    dict(latestArvDt=None, schArvDt=DAY + " 19:13"), dict(latestArvDt=123),
])
def test_no_extra_poll_from_invalid_or_different_estimate(invalid):
    q = plan(CZ)
    rows = [dict(CZ_ROW, **invalid)]
    assert not feed.note_departures(q, CZ, rows, "AKUURC", NOW)


def test_only_same_airborne_flight_can_set_eta_and_two_bonus_visits_total():
    q = plan(CZ)
    q["pending"] = []
    rows = [CZ_ROW, dict(CZ_ROW, fltNr="CZ6864", ocFltNr="CZ6864", fltSts="PLN",
                         actDepDt="", latestArvDt=DAY + " 22:33")]
    airborne = feed.note_departures(q, CZ, rows, "AKUURC", NOW)
    clocks = watch.pending_times(CZ, rows, "AKUURC", DAY)
    assert airborne == [DAY + " 19:01"] and len(clocks) == 2
    watch.follow_delays(q, NOW, "AKUURC", clocks, airborne=airborne)
    assert q["pending"] == [[1161, "AKUURC"]]
    assert len(q["revisits"]) == 8
    later = NOW.replace(hour=19, minute=22)
    watch.record(q, later, "AKUURC", 0, True)
    for pair in ("AKUURC", "KHGURC", "URCHTN"):
        watch.follow_delays(q, later, pair, clocks, airborne=airborne)
    assert q["pending"] == [[1202, "KHGURC"]]
    assert q["evening_revisits"] == ["AKUURC", "KHGURC"]
    for row in [dict(CZ_ROW, fltSts="ARR"), dict(CZ_ROW, latestArvDt=DAY + " 19:49")]:
        assert not feed.note_departures(q, CZ, [CZ_ROW, row], "AKUURC", NOW)


def test_exhausted_or_late_day_keeps_tomorrow_followup():
    eta = [DAY + " 19:11"]
    for now, q, hints in [
        (NOW.replace(hour=17), plan(), eta), (NOW, plan(), []),
        (NOW, dict(plan(), used=143), eta), (NOW, dict(plan(), source="airline_3u"), eta),
        (NOW, plan(), ["2027-01-02 00:24"]), (NOW, plan(), [DAY + " 23:11"]),
        (NOW, dict(plan(), pending=[[1110, "CTULXA"], [1250, "CTULXA"]]), eta),
    ]:
        watch.record(q, now, "CTULXA", 0, True)
        watch.follow_delays(q, now, "CTULXA", eta, airborne=hints)
        assert "evening_revisits" not in q
        assert "CTULXA" in q["late"] or any(p == "CTULXA" for t, p in q["pending"])


def test_last_two_calls_go_to_departure_then_confirmed_landing(tmp_path, monkeypatch):
    q = dict(plan(), used=142, pending=[[1130, "CTULXA"]])
    del q["source"]  # Existing checkpoint from before the 3U rollout.
    q["gap_review"] = dict(day="2026-12-31", selected=[], checked=[])
    state = dict(day=DAY, today_watch=q, jobs=[["TV9988", 1]], cursor=0,
                 checked=0, received=0)
    calls = []

    async def query(client, source, pair, day):
        calls.append((pair, day))
        row = TV_ROW if len(calls) == 1 else dict(TV_ROW, ArrivalDateTime={"Actual": DAY + " 19:13"})
        return [{"FlightLegInfo": [row]}]

    monkeypatch.setattr(feed, "request_status", query)

    def sweep(minutes):
        now = NOW + timedelta(minutes=minutes)
        state["checked"] = 0
        events = []
        asyncio.run(feed.collect(None, TV, state, now, tmp_path / "flights", None,
                                 {"CTU", "LXA"}, {"B-1234": ("A319", "780001")}, events))
        assert not events and not state["cursor"]

    sweep(0)
    assert not calls and q["source"] == TV
    sweep(15)
    assert q["departures"]["CTULXA"][0][0] == "TV9819" and not q["received"]
    assert q["pending"] == [[1170, "CTULXA"]] and q["used"] == 143
    sweep(40)
    assert len(calls) == 1
    sweep(55)
    sweep(75)
    assert calls == [("CTULXA", DAY)] * 2
    assert not q["departures"] and not q["pending"] and q["used"] == 144
    assert q["received"] == 1 and q["evening_revisits"] == ["CTULXA"]
    history.store(tmp_path / "movements", state["checks"], NOW + timedelta(minutes=75))
    assert history.local_pending([tmp_path / "movements"], "TV9819", DAY, DAY, ()) == [
        [DAY, "CTU", "LXA", "16:32", "19:13"]]


def test_in_flight_gap_only_spends_surplus_after_ordinary_delay_and_evening_reserves():
    now = NOW.replace(hour=16, minute=40)
    q = dict(plan(CZ), used=132, pending=[[1380, "YINURC"]],
             revisits=plan()["revisits"][:6],
             gap_review=dict(selected=["CZ1", "CZ2", "CZ3"], checked=[]))
    eta = [DAY + " 17:15"]
    # 132 used, 1 regular poll, 3 gap checks, 2 ordinary and 2 evening retries,
    # 4 historical queries. No spare slot until one of the gap checks is complete.
    watch.follow_delays(q, now, "YINURC", eta, airborne=eta)
    assert q["pending"] == [[1380, "YINURC"]]
    q["gap_review"]["checked"].append("CZ1")
    watch.follow_delays(q, now, "YINURC", [*eta, DAY + " 19:00"], airborne=eta)
    assert q["pending"] == [[1055, "YINURC"], [1380, "YINURC"]]
    assert q["airborne_revisits"] == ["YINURC"]
    assert len(q["revisits"]) == 6 and not q.get("evening_revisits")
    assert watch._spare_today(q) == 2
    assert not watch.due(q, now.replace(hour=17, minute=34))
    assert watch.due(q, now.replace(hour=17, minute=35)) == ["YINURC"]


@pytest.mark.parametrize("source", [CZ, TV])
def test_long_poll_gap_does_not_suppress_original_visit_or_late_retry(source):
    now = NOW.replace(hour=14, minute=0)
    q = dict(plan(source), used=91, pending=[[1100, pair] for pair in ("AKUURC", "KHGURC", "YINURC")])
    eta = [DAY + " 15:00"]
    for pair in ("AKUURC", "KHGURC", "YINURC"):
        watch.follow_delays(q, now, pair, eta, airborne=eta)
    assert q["airborne_revisits"] == ["AKUURC", "KHGURC"]
    assert q["pending"][:2] == [[920, "AKUURC"], [920, "KHGURC"]]
    mid = now.replace(hour=15, minute=20)
    watch.record(q, mid, "AKUURC", 0, True)
    watch.follow_delays(q, mid, "AKUURC", eta, airborne=eta)
    assert [v for v in q["pending"] if v[1] == "AKUURC"] == [[1100, "AKUURC"]]
    watch.record(q, NOW, "AKUURC", 0, True)
    watch.follow_delays(q, NOW, "AKUURC", [DAY + " 19:00"], airborne=[DAY + " 19:00"])
    assert q["evening_revisits"] == ["AKUURC"]
    assert watch._visits_added(q, "AKUURC") == 2
    assert q["pending"][-1] == [1160, "AKUURC"]


@pytest.mark.parametrize("why", ["schedule", "3u", "tomorrow", "short_gap", "already_visited", "old_plan"])
def test_no_extra_lookups_for_ineligible_busy_route(why):
    q = dict(plan(CZ), used=100, pending=[[1380, "YINURC"]])
    now = NOW.replace(hour=16, minute=40)
    hints = [DAY + " 17:15"]
    if why == "tomorrow":
        hints = ["2027-01-02 00:01"]
    elif why == "3u":
        q["source"] = "airline_3u"
    elif why == "short_gap":
        q["pending"][0][0] = 1234
    elif why == "already_visited":
        q["revisits"][0] = "YINURC"
    elif why == "old_plan":
        q["day"] = "2026-12-31"
    watch.follow_delays(q, now, "YINURC", [DAY + " 17:15"], airborne=[] if why == "schedule" else hints)
    assert "airborne_revisits" not in q and len(q["pending"]) == 1


def test_busy_route_uses_airline_landing_instead_of_hint(tmp_path, monkeypatch):
    now = NOW.replace(hour=16, minute=40)
    q = dict(plan(CZ), used=99, pending=[[1000, "YINURC"], [1380, "YINURC"]],
             gap_review=dict(day="2026-12-31", selected=[], checked=[]))
    state = dict(day=DAY, today_watch=q, jobs=[], cursor=0, checked=0, received=0)
    airborne = dict(CZ_ROW, fltNr="CZ6824", ocFltNr="CZ6824", depArp="YIN", actDepArp="YIN",
                    schDepDt=DAY + " 16:00", actDepDt=DAY + " 16:12", latestArvDt=DAY + " 17:15")
    arrived = dict(airborne, fltSts="ARR", actArvArp="URC", actArvDt=DAY + " 17:18")
    calls = []

    async def query(client, source, pair, day):
        calls.append((source, pair, day))
        return [airborne if len(calls) == 1 else arrived]

    monkeypatch.setattr(feed, "request_status", query)

    def sweep(minutes):
        state["checked"] = 0
        events = []
        asyncio.run(feed.collect(None, CZ, state, now + timedelta(minutes=minutes),
                                 tmp_path / "flights", None, {"YIN", "URC"},
                                 {"B-1234": ("B738", "780001")}, events))
        assert not events  # A clock never supplies an aircraft.

    sweep(0)
    assert q["departures"]["YINURC"][0][0] == "CZ6824" and q["received"] == 0
    sweep(54)
    assert calls == [(CZ, "YINURC", DAY)]
    sweep(55)
    assert q["pending"] == [[1380, "YINURC"]] and q["used"] == 101 and not q["departures"]
    history.store(tmp_path / "movements", state["checks"], now + timedelta(minutes=55))
    assert history.local_pending([tmp_path / "movements"], "CZ6824", DAY, DAY, ()) == [
        [DAY, "YIN", "URC", "16:12", "17:18"]]
