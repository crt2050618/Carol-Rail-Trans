"""Public board arrival confirmation. A stop never implies a through airframe."""
import asyncio
from datetime import datetime, timedelta
import json

import httpx
import pytest

import hangzhou_feed as h
from backend.flight_legs import PENDING, apply_evidence
from movement_feed import airport_names

NOW = datetime(2026, 12, 30, 21, 55, tzinfo=h.BJT)
DAY = "2026-12-30"
CODES = {"HGH", "XIY", "YIN", "URC", "LYI", "INC"}
NAMES = airport_names(CODES)
FIX = dict(flight_date=DAY, flight_no="MU2274", callsign="CES2274", source="adsb_lol",
           registration="B-8648", icao_hex="781087", actual_aircraft="A321", status=PENDING,
           captured_at=DAY + "T20:16:02+08:00", origin="", destination="")
OTHER = dict(FIX, registration="B-329M", icao_hex="781DA8", actual_aircraft="A20N",
             captured_at=DAY + "T18:23:01+08:00")
TAILS = {r["registration"]: (r["actual_aircraft"], r["icao_hex"]) for r in (FIX, OTHER)}


class Index:
    positions = {"HGH": (30.23, 120.43), "XIY": (34.44, 108.75)}
    route = ("YIN", "XIY", "HGH")

    def itinerary(self, cs):
        return self.route if cs == "CES2274" else None


def page():
    vals = ("<p>MU2274</p>", "空客A321(窄体大型)", "东方航空", "伊宁", "西安/咸阳", "",
            DAY + " 22:00:00", DAY + " 21:27:59", DAY + " 21:27:00", "<span>到达</span>")
    fields = "".join(f'<div class="{k} fl">{v}</div>' for k, v in zip(h.COLUMNS, vals))
    return ('<input value="MU2274" name="identity">航班号 机型 航空公司 始发站 经停站1 经停站2 '
            '计划到达时间 变更到达时间 实际到达时间 <!-- 航站楼 --> 状态 <div class="timetable_list">'
            f'<div class="timetable_item clearfix">{fields}</div></div>'
            '<script>var unused = \'<div class="timetable_item clearfix">\';</script>')


def test_buffer_replay_recovers_one_more_ambiguous_clock_idempotently(tmp_path):
    from backend.services.providers import VrsBulkRouteIndex
    from radar_buffer import replay

    idx = VrsBulkRouteIndex(tmp_path)
    idx.routes["CES2274"] = ("YIN", "XIY", "HGH")
    current = {"MU2274|": dict(FIX, captured_at=DAY+"T22:50:00+08:00")}
    stamp = int(datetime.fromisoformat(FIX["captured_at"]).timestamp())
    sample = (stamp, [["CES2274", "A321", "B-8648", "781087"]], "adsb_fi")
    for _ in range(2):
        replay([sample], tmp_path, DAY, current, idx, CODES, {})
    assert current["MU2274|"]["radar_times"] == [[stamp, "adsb_fi"]]
    assert len(current) == 1


def test_other_mainland_stopovers_retain_discrete_clocks_without_crossing_a_stop():
    from backend.services.cloud_git import merge_rows
    from backend.flight_legs import merge_radar_times

    late = dict(FIX, captured_at=DAY+"T22:50:00+08:00")
    early = dict(FIX, source="adsb_fi", captured_at=DAY+"T18:23:00+08:00")
    item, _ = h.arrival(page(), "MU2274", NOW, NAMES, Index())
    def arrivals(row):
        return list(h.match_radar([item], DAY, [row], Index(), TAILS, NOW + timedelta(hours=2), source=h.SOURCE))

    # A sighting before and one after a flight cannot prove one in between.
    combined = merge_radar_times(late, early)
    assert len(combined["radar_times"]) == 1
    assert not arrivals(combined)
    assert not arrivals(merge_radar_times(combined, OTHER))
    resolved, = merge_rows([combined], [FIX])
    assert merge_rows([FIX], [resolved]) == [resolved]
    event, = arrivals(resolved)
    assert event["radar_captured_at"] == FIX["captured_at"]
    assert event["registration"] == FIX["registration"]
    for field, value in [("flight_date","2026-12-29"), ("callsign","CES2273"),
                         ("registration","B-329M"), ("icao_hex","781DA8"),
                         ("actual_aircraft","A20N"), ("source","demo")]:
        assert merge_radar_times(combined, dict(FIX, **{field: value})) == combined
    for fields in [{"status":"observed"}, {"registration":"N12345"}, {"callsign":""}]:
        row = dict(late, **fields)
        assert merge_radar_times(row, dict(FIX, **fields)) == row


def test_ordered_arrival_and_day():
    item, allowed = h.arrival(page(), "MU2274", NOW, NAMES, Index())
    assert item == ("MU2274", "XIY", "HGH", "", "21:27", True)
    assert "A321" in allowed and "A20N" not in allowed
    swapped = Index()
    swapped.route = ("XIY", "YIN", "HGH")
    assert h.arrival(page(), "MU2274", NOW, NAMES, swapped) is None
    assert h.arrival(page(), "MU2274", NOW + timedelta(days=1), NAMES, Index()) is None
    assert h.arrival(page(), "MU2274", NOW - timedelta(minutes=30), NAMES, Index()) is None


@pytest.mark.parametrize("before,after", [
    ("到达</span>", "计划</span>"), ("2026-12-30 21:27:00", ""), ("2026-12-30 21:27:00", "2026-12-29 21:27:00"),
    ("西安/咸阳", "乌鲁木齐/天山"), ("西安/咸阳", ""), ("东方航空", "长龙航空"), ("伊宁", "北京"),
    ("<p>MU2274", "<p>GJ8618"), ("空客A321", "A3"), ('class="stop fl"></div>', 'class="stop fl">银川</div>'),
    ('<div class="timetable_list">', '<div class="timetable_list"><div class="timetable_item clearfix"></div>'),
])
def test_ambiguous_or_incomplete_board(before, after):
    assert before in page()
    assert not h.arrival(page().replace(before, after), "MU2274", NOW, NAMES, Index())


@pytest.mark.parametrize("token", ["实际到达时间", "number fl", 'name="identity"'])
def test_unknown_layout(token):
    with pytest.raises(ValueError):
        h.arrival(page().replace(token, "changed"), "MU2274", NOW, NAMES, Index())


def test_one_check_and_no_airframe_transfer(tmp_path):
    async def run(text, rows, expected):
        (tmp_path / (DAY + ".json")).write_text(json.dumps(rows), encoding="utf8")
        calls, state, events = [], {}, []

        def respond(req):
            calls.append(str(req.url))
            return httpx.Response(200, text=text)

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            for delay in (0, 1, 11):
                await h.collect(client, state, NOW + timedelta(minutes=delay), NAMES, CODES,
                                Index(), TAILS, tmp_path, events)
        assert calls == [h.BOARD.format("MU2274")]
        assert len(events) == expected
        return events

    rows = [dict(FIX, prior_observations=[OTHER])]
    events = asyncio.run(run(page(), rows, 1))
    hit, = events
    assert hit["registration"] == "B-8648" and hit["actual_aircraft"] == "A321"
    assert (hit["origin"], hit["destination"], hit["source"]) == ("XIY", "HGH", "airport_hgh")
    assert hit["arr_time_actual"] == "21:27" and hit["radar_captured_at"] == FIX["captured_at"]
    saved = apply_evidence(rows, events)
    assert saved == apply_evidence(saved, events) and saved[0] == rows[0]
    assert not h.candidate(saved, Index(), CODES, TAILS, NOW, {})
    stronger = dict(hit, source="manual_import", registration="B-8888")
    assert apply_evidence([stronger], events) == [stronger]
    asyncio.run(run(page().replace("空客A321", "空客A320"), rows, 0))
    conflict = dict(OTHER, captured_at=DAY + "T20:40:00+08:00")
    asyncio.run(run(page(), [dict(FIX, prior_observations=[conflict])], 0))


@pytest.mark.parametrize("change", [
    dict(callsign="XXX2274"), dict(registration="B-8888"), dict(icao_hex="000000"),
    dict(source="manual_import"), dict(captured_at=DAY + "T14:01:00+08:00"),
    dict(captured_at=DAY + "T21:50:00+08:00"), dict(captured_at="invalid"), dict(status="landed"),
])
def test_no_request_without_pending_radar(change):
    assert not h.candidate([dict(FIX, **change)], Index(), CODES, TAILS, NOW, {})
