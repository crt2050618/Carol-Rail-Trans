"""Xiamen actual clocks, operating sectors, joins, and incremental collection."""
import asyncio
from datetime import datetime, timedelta
import json

import httpx
import pytest

from backend.aviation_ref import AIRPORTS
from backend.flight_legs import PENDING, apply_evidence
from movement_feed import airport_names
import xiamen_feed as x


NOW = datetime(2026, 12, 30, 13, 0, tzinfo=x.BJT)
DAY = NOW.date().isoformat()
ARR = ["MF8094", "厦门航空", "T3", "盐城", "哈尔滨", "6:55", "", "13:00", "12:41", "到达", "02"]
DEP = ["SC4786", "山东航空", "T4", "青岛", "长春", "6:30", "6:37", "12:00", "", "起飞", "72"]
FIX = dict(flight_date=DAY, flight_no="MF8094", origin="", destination="", callsign="CXA8094",
           source="adsb_lol", actual_aircraft="B738", registration="B-5602", icao_hex="780793",
           captured_at=DAY + "T12:05:57+08:00", status=PENDING)
TAILS = {"B-5602": ("B738", "780793"), "B-5560": ("B738", "7806E9")}
NAMES = airport_names(AIRPORTS)


class Index:
    positions = {"XMN": (24.54, 118.13), "YNZ": (33.43, 120.20), "TAO": (36.36, 120.09)}
    routes = {"CXA8094": ("HRB", "YNZ", "XMN"), "CDG4786": ("XMN", "TAO", "CGQ")}

    def itinerary(self, cs):
        return self.routes.get(cs)


def html(row, direction="arr"):
    fields = "".join(f"<a href='#'>&nbsp;{v}</a>" for v in row)
    head = "航班号 航空公司 航站楼 经停 " + ("始发" if direction == "arr" else "目的")
    return ("数据刷新时间：2026/12/30 12:59:20 " + head +
            f" 预计起飞 实际起飞 预计降落 实际降落 状态 登机口 <li>{fields}</li>第1/13页")


def moves(row=ARR, direction="arr", index=Index()):
    return x.movements([row], direction, NOW, NAMES, AIRPORTS, index)


def test_reporting_airport_is_adjacent_and_estimates_are_ignored():
    when, items, more = x.board_page(html(ARR), "arr", 1, NOW)
    assert when.minute == 59 and items == [ARR] and more
    assert moves() == [("MF8094", "YNZ", "XMN", "", "12:41", True)]
    assert moves(DEP, "dep") == [("SC4786", "XMN", "TAO", "06:37", "", True)]
    assert moves([*ARR[:3], "YNZ,", *ARR[4:]]) == moves()
    hit, = x.match(moves(), DAY, [FIX], Index(), TAILS, NOW)
    assert hit["registration"] == "B-5602" and hit["source"] == "airport_xmn"
    assert hit["origin"] == "YNZ" and hit["destination"] == "XMN"
    assert hit["arr_time_actual"] == "12:41" and hit["status"] == "landed"
    assert not any(k.endswith("_sched") or k.startswith("dep_") for k in hit)
    assert hit["radar_captured_at"] == FIX["captured_at"]
    saved = apply_evidence([FIX], [hit])
    assert apply_evidence(saved, [hit]) == saved
    for src in ("manual_import", "airline_3u", "adsb_fi"):
        original = dict(hit, source=src, registration="B-5560", icao_hex="7806E9")
        assert apply_evidence([original], [hit]) == [original]


@pytest.mark.parametrize("old,new", [("12:59:20", "13:08:00"), ("12:59:20", "10:59:20"),
                                    ("12/30", "12/29"), ("第1/", "第2/"), ("13页", "99页"),
                                    ("实际降落", "计划降落"), ("始发", "目的"), ("02</a>", "02</a><a></a>")])
def test_board_must_correspond_to_request(old, new):
    with pytest.raises(ValueError):
        x.board_page(html(ARR).replace(old, new), "arr", 1, NOW)


@pytest.mark.parametrize("field,value", [(1, "其他航空"), (3, "上海"), (3, "YNZ,TAO"),
                                        (4, "北京"), (4, "成都（天府）"), (8, ""), (8, "13:03"),
                                        (9, "取消"), (9, "途中"), (8, "0:25"), (6, "23:01")])
def test_no_unconfirmed_or_overnight_leg(field, value):
    item = ARR.copy()
    item[field] = value
    assert not moves(item)


@pytest.mark.parametrize("patch", [dict(callsign="CXA8095"), dict(source="manual_import"),
                                   dict(icao_hex="7806E9"), dict(actual_aircraft="A321"),
                                   dict(captured_at=DAY+"T08:45:01+08:00"),
                                   dict(captured_at=DAY+"T12:42:00+08:00"),
                                   dict(origin="HRB", destination="XMN", status="observed")])
def test_no_reuse_of_other_leg_or_unverified_radar(patch):
    assert not x.match(moves(), DAY, [dict(FIX, **patch)], Index(), TAILS, NOW)


def test_competing_tails_and_absent_route():
    second = dict(FIX, registration="B-5560", icao_hex="7806E9")
    assert not x.match(moves(), DAY, [FIX, second], Index(), TAILS, NOW)
    idx = Index()
    idx.routes = {}
    assert not moves(ARR, index=idx)
    direct = ARR.copy()
    direct[3:7] = ["", "盐城", "10:40", "10:55"]
    item = moves(direct, index=idx)
    row, = x.match(item, DAY, [FIX], idx, TAILS, NOW)
    assert row["dep_time_actual"] == "10:55" and row["arr_time_actual"] == "12:41"
    direct[6] = ""
    assert not moves(direct, index=idx)
    direct[6] = "12:23"
    assert not moves(direct, index=idx)


def test_one_page_at_a_time_and_short_recheck_after_radar_arrives(tmp_path):
    requests = []
    departure = DEP.copy()
    departure[6:8] = ["12:31", "17:50"]

    def serve(req):
        requests.append(req)
        direction = "arr" if "lkdd" in req.url.path else "dep"
        return httpx.Response(200, text=html(ARR if direction == "arr" else departure, direction))

    async def run():
        state, events = {}, []
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
            async def once(now):
                await x.collect(client, state, now, NAMES, AIRPORTS, Index(), TAILS, tmp_path, events)
            await once(NOW)
            assert len(requests) == 1 and not events and state["dep"] == 2
            await once(NOW)
            assert len(requests) == 1
            assert state["pending"][0][:3] == ["SC4786", "XMN", "TAO"]
            late = dict(FIX, flight_no="SC4786", callsign="CDG4786", registration="B-5560",
                        icao_hex="7806E9", captured_at=DAY + "T12:53:00+08:00")
            (tmp_path / (DAY + ".json")).write_text(json.dumps([FIX, late]))
            await once(NOW + timedelta(minutes=10))
            assert state["arr"] == 2 and state["direction"] == "dep"
            assert len(requests) == 2 and state["matched"] == 2 and len(events) == 2
            assert not state["pending"]
            with pytest.raises(ValueError):
                await once(NOW + timedelta(minutes=20))
            assert state["dep"] == 2 and len(events) == 2

    asyncio.run(run())
