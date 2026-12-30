"""Hangzhou Xiaoshan. Verify the final leg of a missing domestic stopover."""
from datetime import datetime, timedelta
from html import unescape
import re

from backend.aviation_ref import REGIONAL_TYPES, flight_identity, flight_no_to_callsign, get_airline_info
from backend.flight_legs import PENDING, RADAR, distance
from backend.services.cloud_git import read_rows
from western_feed import BJT, WEST
from xiamen_feed import NUMBER, match as match_radar

SOURCE = "airport_hgh"
BOARD = "https://www.hzairport.com/flight/arrive/identity/{}/p/1.html"
HEADER = "航班号机型航空公司始发站经停站1经停站2计划到达时间变更到达时间实际到达时间状态"
COLUMNS = ["station", "number", "company", "stop", "stop", "stop", "time", "time", "time", "end"]
CARRIERS = {"MU": "东方航空", "CZ": "南方航空", "CA": "国际航空", "KN": "中国联合航空"}
NAMES = {"阿勒泰雪都": "AAT", "运城张孝": "YCU", "克拉玛依古海": "KRY"}
# The board can describe a family. A specific variant is always supplied by
# the observed transponder and the independent registration index.
MODELS = {
    "空客A319": {"A319", "A19N"}, "空客A320": {"A320", "A20N"},
    "空客A321": {"A321", "A21N"}, "空客A320NEO": {"A20N"}, "空客A321NEO": {"A21N"},
    "波音B737-700": {"B737"}, "波音B737-800": {"B738"}, "波音B737-MAX8": {"B38M"},
    "COMAC C919": {"C919"}, "COMAC C909": {"C909"}, "ARJ21-700": {"C909"},
    "E190": {"E190"}, "E195": {"E195"}, "CRJ900": {"CRJ9"},
}


def _plain(text):
    return " ".join(unescape(re.sub(r"<[^>]*>", "", text)).split())


def arrival(text, fn, now, names, index):
    """Require a single dated actual arrival and the same ordered route in both sources."""
    text = re.sub(r"<!--.*?-->|<script\b.*?</script>", "", text, flags=re.I | re.S)
    header, sep, board = text.partition('<div class="timetable_list">')
    identity = re.findall(r'<input\b(?=[^>]*\bname="identity")[^>]*\bvalue="([^"]*)"', header)
    if (not sep or not NUMBER.fullmatch(fn) or identity != [fn]
            or not _plain(header).replace(" ", "").endswith(HEADER)):
        raise ValueError("Unexpected HGH arrival page")
    items = board.split('<div class="timetable_item clearfix">')[1:]
    if len(items) != 1:
        return None
    cells = re.findall(r'<div class="(\w+) (?:fl|fr)">(.*?)</div>', items[0], re.S)[:10]
    if [col for col, _ in cells] != COLUMNS:
        raise ValueError("Unexpected HGH columns")
    number, label, carrier, outer, via, extra, plan, _, actual, status = [_plain(v) for _, v in cells]
    if (fn != number or status != "到达" or not actual or not via or extra
            or carrier not in {get_airline_info(fn[:2])["name_zh"], CARRIERS.get(fn[:2])}):
        return None
    allowed = MODELS.get(re.split(r"[(（]", label)[0].strip().upper())
    if not allowed:
        return None
    day = now.date().isoformat()
    if any(not re.fullmatch(day + r" \d\d:\d\d:\d\d", clock) for clock in (plan, actual)):
        return None
    event = datetime.strptime(actual, "%Y-%m-%d %H:%M:%S").replace(tzinfo=BJT)
    if event > now or now - event > timedelta(hours=5):
        return None

    def airport(name):
        key = name.replace("/", "")
        return names.get(key) or NAMES.get(key)

    route = (airport(outer), airport(via), "HGH")
    if (not all(route) or len(set(route)) != 3
            or index.itinerary(flight_no_to_callsign(fn)) != route):
        return None
    return (fn, route[1], "HGH", "", actual[11:16], True), allowed


def candidate(rows, index, airports, tails, now, checked):
    """Spend one request on an unresolved incoming sector. Prefer western connections."""
    assigned = set()
    waiting = {}
    day = now.date().isoformat()
    for row in rows:
        if row.get("flight_date") != day:
            continue
        if row.get("status") != PENDING:
            if row.get("destination") == "HGH":
                assigned.add(flight_identity(row["flight_no"]))
            continue
        fn, cs = row["flight_no"], row.get("callsign")
        model = row.get("actual_aircraft")
        if (row.get("source") not in RADAR or not NUMBER.fullmatch(fn) or not cs
                or flight_no_to_callsign(fn) != cs or fn in checked
                or tails.get(row.get("registration")) != (model, row.get("icao_hex"))):
            continue
        route = index.itinerary(cs)
        if (not route or len(route) != 3 or route[-1] != "HGH"
                or len(set(route)) != 3 or not set(route) <= airports
                or not all(index.positions.get(a) for a in route[-2:])):
            continue
        try:
            seen = datetime.fromisoformat(row["captured_at"])
            if not seen.tzinfo or seen.astimezone(BJT).date() != now.date():
                continue
        except (ValueError, KeyError, TypeError):
            continue
        # Time a check near the end of a leg. The estimate only controls the
        # queue. No scheduled times or inferred sectors are written.
        km = distance(index.positions[route[1]], index.positions["HGH"])
        minutes = (now - seen).total_seconds() / 60
        if max(12, min(80, km / 19)) <= minutes <= 260:
            waiting[fn] = (not bool(set(route) & WEST), model not in REGIONAL_TYPES,
                           abs(minutes - min(105, km / 16 + 21)), fn)
    candidates = [rank for fn, rank in waiting.items() if flight_identity(fn) not in assigned]
    return min(candidates)[-1] if candidates else None


async def collect(client, state, now, names, airports, index, tails, directory, events):
    if not tails or not directory or now.hour < 7 or state.get("next_read", "") > now.isoformat():
        return
    day = now.date().isoformat()
    path = directory / (day + ".json")
    if not path.is_file():
        return
    if state.get("day") != day:
        state.update(day=day, looked_up={})
    checked = {fn: stamp for fn, stamp in state["looked_up"].items() if stamp > now.isoformat()}
    rows = read_rows(path.read_bytes(), day)
    fn = candidate(rows, index, airports, tails, now, checked)
    if not fn:
        return
    state["next_read"] = (now + timedelta(minutes=9)).isoformat(timespec="seconds")
    response = await client.get(BOARD.format(fn), follow_redirects=False)
    response.raise_for_status()
    if len(response.content) > 250000:
        raise ValueError("Oversized HGH board")
    result = arrival(response.content.decode("utf-8"), fn, now, names, index)
    checked[fn] = (now + timedelta(minutes=60 if not result else 260)).isoformat(timespec="seconds")
    state.update(checked=1, received=int(bool(result)), looked_up=checked)
    if result:
        item, allowed = result
        for hit in match_radar([item], day, rows, index, tails, now, source=SOURCE):
            if hit["actual_aircraft"] in allowed:
                events.append(hit)
                state["matched"] = 1
