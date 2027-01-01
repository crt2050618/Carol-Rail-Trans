"""Public airline and airport movement boards. No forecast or schedule-only writes."""
from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from html import unescape
from html.parser import HTMLParser
import json
import re

import httpx
import haikou_feed
import xiamen_feed
import hangzhou_feed
import sanya_feed
import western_feed
from western_feed import PLATEAU, WEST
from backend import movement_history as history
from backend.flight_legs import PENDING, RADAR, observed

from backend.aviation_ref import (AIRCRAFT_TYPES, REGIONAL_TYPES, airframe_correction,
                                  flight_identity, flight_no_to_callsign, get_airport_info,
                                  normalize_aircraft_code, normalize_registration)

BJT = timezone(timedelta(hours=8))
HNA = "https://new.hnair.com/hainanair/ibe/common/flightDynamic"
CTU = "https://www.cdairport.com/dynamic3.aspx"
HYN = "https://www.tzairport.cn/home/view/"
HEADERS = {"User-Agent": "AeroPattern/1.0 (+https://github.com/crt2050618/Carol-Rail-Trans)"}
CARRIERS = frozenset("HU CN JD PN 8L GS GX FU UQ 9H Y8".split())
FLIGHT = re.compile(r"[A-Z0-9]{2}[0-9]{1,4}[A-Z]?")
CLOCK = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")


def tail_index(aircraft):
    """Reverse the local tar1090 file. Never choose between conflicting identities."""
    result = {}
    for hx, (reg, ac) in aircraft.items():
        if not reg.startswith("B-") or not re.fullmatch(r"[A-F0-9]{6}", hx):
            continue
        if reg in result and result[reg] != (ac, hx):
            result[reg] = None
        elif reg not in result:
            result[reg] = (ac, hx) if ac in AIRCRAFT_TYPES else None
    return result


class _Details(HTMLParser):
    """Read only public flight detail rows, not page/session/user data."""
    def __init__(self):
        super().__init__()
        self.rows = []
        self.fields = None

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "form":
            self.fields = [] if attr.get("name") == "flightDetailsForm" else None
        elif tag == "input" and self.fields is not None:
            match = re.fullmatch(r"FlightDetails/Flight\$(\d+)\$/([A-Za-z/]+)", attr.get("name") or "")
            if match:
                self.fields.append((match[1], match[2], (attr.get("value") or "").strip()))

    def handle_endtag(self, tag):
        if tag == "form" and self.fields is not None:
            # A through-flight summary contains multiple leg numbers. Never
            # attach its outer departure/arrival times to an intermediate stop.
            if len({x[0] for x in self.fields}) == 1:
                fields = {k: v for _, k, v in self.fields}
                if len(fields) == len(self.fields):
                    self.rows.append(fields)
            self.fields = None


def _actual(block, label):
    match = re.search(label + r'\s*</div>\s*<div\s+class="result-time">\s*(\d\d:\d\d)\s*</div>', block)
    return match[1] if match and CLOCK.fullmatch(match[1]) else ""


def hna_rows(text, fn, day, airports, tails, now):
    """Accept a dated, completed domestic segment with its own tail and both actual times."""
    if not FLIGHT.fullmatch(fn) or fn[:2] not in CARRIERS:
        return []
    rows = {}
    for block in re.split(r'<div\s+class="flight-info-wrap(?:\s+flight-bounds)?">', text)[1:]:
        block = block.partition("</form>")[0] + "</form>"
        if 'class="trip-status arrived"' not in block:
            continue
        parser = _Details()
        parser.feed(block)
        if len(parser.rows) != 1:
            continue
        fields = parser.rows[0]
        a, b = fields.get("Departure", ""), fields.get("Arrival", "")
        number = fields.get("AirLine", "") + fields.get("FlightNumber", "")
        # A changed operation may be listed under its published number but
        # carry the N suffix in the detail form. Require an explicit local label.
        revision = (number == fn + "N" and fields.get("AirLine") == fn[:2]
                    and re.search(r'class="logo-wrap">[^<]*<img [^>]*></span>\s*<span>\s*'
                                  + re.escape(fn) + r'\s*</span>', block))
        if (fields.get("FlightStatus") != "ARRIVED" or fields.get("DepartureDate") != day
                or (number != fn and not revision)
                or a == b or a not in airports or b not in airports
                or not re.fullmatch("[A-Z]{6}", a + b)):
            continue
        dep, arr = _actual(block, "实际离地"), _actual(block, "实际到港")
        if not dep or not arr:
            continue
        raw = fields.get("Equipment/AircraftTailNumber", "").strip().upper()
        # Chinese registrations such as B-32JM can have two trailing letters.
        tail = "B-" + raw[1:] if re.fullmatch("B[0-9][A-Z0-9]{3}", raw) else normalize_registration(raw)
        if not re.fullmatch("B-[A-Z0-9]{4}", tail) or not tails.get(tail):
            continue
        ac, hx = tails[tail]
        if ac not in AIRCRAFT_TYPES:
            continue
        try:
            sched = datetime.fromisoformat(fields["DepartureDateTime/Scheduled"])
            if sched.date().isoformat() != day or sched.tzinfo is not None:
                continue
            airborne = datetime.fromisoformat(day + "T" + dep)
            if airborne < sched - timedelta(hours=12):
                airborne += timedelta(days=1)
            landed = datetime.combine(airborne.date(), datetime.strptime(arr, "%H:%M").time())
            if landed < airborne:
                landed += timedelta(days=1)
            if (not timedelta(minutes=10) <= landed - airborne <= timedelta(hours=10)
                    or landed.replace(tzinfo=BJT) > now + timedelta(minutes=2)
                    or airborne < sched - timedelta(hours=2)):
                continue
        except (ValueError, KeyError, TypeError):
            continue
        row = observed(fn, day, a, b, ac, "airline_hna", now, tail, hx,
                       dep_time_actual=dep, arr_time_actual=arr, status="landed",
                       model_source="tar1090", dep_time_sched=sched.strftime("%H:%M"))
        if revision:
            row["provider_flight_no"] = number
        # The local snapshot contract permits one destination per origin.
        if a in rows and rows[a] != row:
            return []
        rows[a] = row
    return list(rows.values())


async def _response(client, method, url, **kwargs):
    response = await client.request(method, url, **kwargs)
    response.raise_for_status()
    if response.url.host != httpx.URL(url).host or len(response.content) > 1_500_000:
        raise ValueError("Unexpected movement page")
    return response.content.decode("utf-8-sig")


async def hna_query(client, fn, day, airports, tails, now):
    values = {"searchMode": "Flight", "searchSource": "Tab",
              "Search/AirLineInformation$1$/airLine": fn[:2],
              "Search/FlightNumberInformation$1$/flightNumber": fn[2:],
              "Search/DateInformation$1$/departDate": day}
    text = await _response(client, "POST", HNA + "Result.do", data=values,
                           headers={"Referer": HNA + ".do"})
    if 'class="search-result"' not in text:
        raise ValueError("No airline board")
    return hna_rows(text, fn, day, airports, tails, now)


# Bare names are allowed only for unambiguous airports. Never choose between
# Beijing, Shanghai or Chengdu airports using a city name alone.
ALIASES = {
    "台州": "HYN", "荆州": "SHS", "宜宾": "YBP", "荔波": "LLB", "佛山": "FUO",
    "宜昌": "YIH", "林芝": "LZY", "昌都": "BPX", "日喀则": "RKZ", "阿里": "NGQ",
    "康定": "KGT", "稻城": "DCY", "九寨": "JZH", "九寨沟": "JZH", "甘孜": "GZG",
    "西昌": "XIC", "攀枝花": "PZI", "西双版纳": "JHG", "喀什": "KHG", "伊宁": "YIN",
    "和田": "HTN", "库尔勒": "KRL", "阿克苏": "AKU", "格尔木": "GOQ", "玉树": "YUS",
    "乌鲁木齐天山": "URC", "乌鲁木齐地窝堡": "URC", "宜宾五粮液": "YBP", "泸州": "LZO", "拉萨": "LXA",
    "成都双流": "CTU", "成都天府": "TFU", "北京首都": "PEK", "北京大兴": "PKX",
    "上海虹桥": "SHA", "上海浦东": "PVG", "重庆": "CKG", "天津": "TSN",
    "济南遥墙": "TNA", "珠海金湾": "ZUH", "哈尔滨": "HRB",
    "蚌埠滕湖": "BFY", "芜湖": "WHA", "安庆": "AQG", "铜仁": "TEN", "郴州": "HCZ",
    "陇南成县": "LNL", "九江": "JIU", "三沙": "XYI", "揭阳汕头": "SWA", "赣州": "KOW",
    "徐州": "XUZ", "菏泽": "HZA", "衢州": "JUZ", "长治": "CIH", "怀化": "HJJ",
    "韶关": "HSC", "永州": "LLF", "柳州": "LZH", "南充": "NAO", "毕节": "BFJ",
    "井冈山": "JGS", "嘉兴南湖": "JNH", "绵阳": "MIG", "阆中古城机场": "LZG", "丽水": "LIJ",
    "亳州": "BZJ", "万县": "WXN", "衡阳": "HNY", "南阳": "NNY", "唐山": "TVS",
    "惠州": "HUZ", "大庸": "DYG", "黄岩": "HYN", "四川达州": "DZH", "运城": "YCU",
    "巴中恩阳": "BZX", "沙市": "SHS", "义乌": "YIW", "信阳": "XAI", "汉中": "HZG",
    "阜阳": "FUG", "邯郸": "HDG",
}


def airport_names(airports):
    options = defaultdict(set)
    for code in airports:
        if len(code) == 3:
            info = get_airport_info(code)
            for name in (info["city"], info["name_zh"]):
                if name and name not in {"上海", "北京", "成都"}:
                    options[name].add(code)
    names = {k: next(iter(v)) for k, v in options.items() if len(v) == 1}
    names.update({k: v for k, v in ALIASES.items() if v in airports})
    return names


def _plain(text):
    return unescape(re.sub(r"<[^>]*>", "", text)).strip()


def hyn_rows(text, direction, names, now):
    """Only the movement adjacent to the reporting airport is demonstrated."""
    rows = []
    for block in text.split('<div class="timetable_item clearfix">')[1:]:
        values = [_plain(v) for v in re.findall(
            r'<div class="(?:station|number|import|stop|time|end) (?:fl|fr)">(.*?)</div>', block, re.S)]
        if len(values) != 8:
            continue
        fn, model, start, end, via1, via2, scheduled, status = values
        if not FLIGHT.fullmatch(fn) or not model or model.endswith("-X"):
            continue
        ac = normalize_aircraft_code(model)
        if ac not in AIRCRAFT_TYPES:
            continue
        try:
            stamp = datetime.strptime(scheduled, "%Y-%m-%d %H:%M:%S").replace(tzinfo=BJT)
        except ValueError:
            continue
        if stamp.date() != now.date() or stamp > now + timedelta(hours=2):
            continue
        if direction == "departure" and status == "已起飞" and names.get(start) == "HYN":
            a, b = "HYN", names.get(via1 or via2 or end)
            fields = dict(status="departed", dep_time_sched=stamp.strftime("%H:%M"))
        elif direction == "arrive" and status in {"到达", "已到达", "已降落", "已落地"} and names.get(end) == "HYN":
            # An arrival-only board cannot resolve the departure date across midnight.
            if stamp.hour < 6:
                continue
            a, b = names.get(via2 or via1 or start), "HYN"
            fields = dict(status="landed", arr_time_sched=stamp.strftime("%H:%M"))
        else:
            continue
        if a and b and a != b:
            rows.append(observed(fn, stamp.date().isoformat(), a, b, ac, "airport_hyn", now, **fields))
    return rows


def ctu_board(text, direction, names):
    """Read yesterday's domestic board. A schedule or a marketing code alone is not an aircraft."""
    if not re.search(r'inout=' + direction + r'&date=-1#nav" class="dr3qh active">昨天', text, re.I):
        raise ValueError("Wrong board date")
    items = []
    for block in re.findall(r"<li\b[^>]*>(.*?)</li>", text, re.S):
        values = [_plain(v) for v in re.findall(r'<span class="dltxt">(.*?)</span>', block, re.S)]
        if len(values) != 8:
            continue
        fn, origin, dest, via, _, sched, _, status = values
        actual = re.fullmatch(r"已于(\d\d:\d\d)(起飞|到达)", status)
        if (not actual or not CLOCK.fullmatch(actual[1]) or not CLOCK.fullmatch(sched)
                or not FLIGHT.fullmatch(fn) or via not in {"", "--"}):
            continue
        a, b = names.get(origin), names.get(dest)
        if not a or not b or a == b:
            continue
        if direction == "D" and (a != "CTU" or actual[2] != "起飞"):
            continue
        if direction == "A" and (b != "CTU" or actual[2] != "到达"):
            continue
        # Avoid assigning a late/early cross-midnight movement to the wrong service date.
        if abs(int(actual[1][:2]) - int(sched[:2])) >= 10:
            continue
        items.append((fn, a, b, actual[1]))
    return items


def ctu_page(text, direction, page, names):
    """Only a verified yesterday board may signal the end of pagination."""
    items = ctu_board(text, direction, names)
    active = re.search(r'class="plnum active">(\d+)', text)
    # Beyond the final page CTU still renders a "next" arrow, but no
    # active page or flights. This can happen after a 502 on the last page.
    numbers = [int(n) for n, label in re.findall(
        r'&page=(\d+)#nav" class="plnum">(\d+)<', text) if int(n) == int(label)]
    if not active:
        if numbers and max(numbers) == page - 1 and 'dltxt' not in text:
            return [], False
        raise ValueError("Missing CTU page")
    if int(active[1]) != page:
        raise ValueError("Wrong CTU page")
    return items, any(n > page for n in numbers)


def ctu_rows(items, rows, index, now):
    """Corroborate actual movements by exact operating callsign, adjacent leg and airborne time."""
    from backend.flight_legs import RADAR, distance

    day = (now.date() - timedelta(days=1)).isoformat()
    flights = defaultdict(list)
    for row in rows:
        if row.get("source") in RADAR and row.get("flight_date") == day:
            flights[row.get("callsign")].append(row)
    matches = {}
    for fn, a, b, actual in items:
        cs = flight_no_to_callsign(fn)
        path = index.itinerary(cs) or ()
        if (a, b) not in zip(path, path[1:]) or a not in index.positions or b not in index.positions:
            continue
        km = distance(index.positions[a], index.positions[b])
        event = datetime.fromisoformat(day + "T" + actual).replace(tzinfo=BJT)
        matches_for_code = []
        for row in flights.get(cs, []):
            if (flight_identity(row["flight_no"]) != flight_identity(fn)
                    or row.get("actual_aircraft") not in AIRCRAFT_TYPES or not row.get("registration")):
                continue
            try:
                at = datetime.fromisoformat(row.get("captured_at", ""))
            except (ValueError, TypeError):
                continue
            if not at.tzinfo or at.astimezone(BJT).date() != event.date():
                continue
            delta = at - event if a == "CTU" else event - at
            if timedelta(0) <= delta <= timedelta(minutes=15, hours=km/520):
                matches_for_code.append(row)
        if len(matches_for_code) != 1:
            continue
        hit = matches_for_code[0]
        extra = (dict(dep_time_actual=actual, status="departed") if a == "CTU"
                 else dict(arr_time_actual=actual, status="landed"))
        candidate = observed(fn, day, a, b, hit["actual_aircraft"], "airport_ctu", now,
                             hit["registration"], hit.get("icao_hex", ""),
                             model_source=hit["source"], radar_captured_at=hit["captured_at"], **extra)
        # Several codeshares can describe one takeoff. Keep only a unique operating match.
        matches.setdefault((a, b, actual), {})[fn] = candidate
    return [next(iter(g.values())) for g in matches.values() if len(g) == 1]


# Discovery seeds are numbers only, never treated as routes or proof of service.
FOCUS = tuple("8L9993 8L9994 PN6391 PN6392 UQ2527 UQ2528 UQ2551 UQ2552 8L9517 8L9518 "
              "GS7615 GS7616 GS7585 GS7586 HU7655 HU7656 PN6285 PN6286".split())


def western_plan(directory, today):
    """Freeze a day's search leads and missing service dates. Never infer flights from either."""
    if not directory:
        return [], []
    from itertools import zip_longest
    dates = defaultdict(set)
    sectors = defaultdict(set)
    covered = defaultdict(set)
    plateau = set()
    available = set()
    for offset in range(1, 8):
        day = (today - timedelta(days=offset)).isoformat()
        path = directory / f"{day}.json"
        if not path.exists():
            continue
        try:
            rows = json.loads(path.read_bytes())
            if not isinstance(rows, list) or not rows:
                continue
            for row in rows:
                fn = row.get("flight_no", "")
                a, b = row.get("origin"), row.get("destination")
                if (row.get("flight_date") == day and a in WEST and b in WEST and a != b
                        and row.get("source") in RADAR | {"adsb_trace", "airline_hna"}
                        and row.get("status") not in (PENDING, "cancelled", "scheduled")
                        and row.get("actual_aircraft") not in (None, "", "UNKNOWN")):
                    name = flight_identity(fn)
                    if name[:2] in CARRIERS:
                        covered[name, offset].add((a, b))
                if (row.get("source") == "airline_hna" and row.get("flight_date") == day
                        and row.get("status") == "landed" and a in WEST and b in WEST
                        and FLIGHT.fullmatch(fn) and fn[:2] in CARRIERS):
                    dates[fn].add(offset)
                    sectors[fn].add((a, b))
                    if offset <= 3 and (a in PLATEAU or b in PLATEAU):
                        plateau.add(fn)
            available.add(offset)
        except (OSError, ValueError, AttributeError, TypeError):
            continue  # a failed discovery read must not change the snapshot
    # Interleave carriers so the cap doesn't consistently cut off GS, PN and UQ.
    recent = {fn for fn, ages in dates.items() if min(ages) <= 3}
    leads = []
    for group in (plateau, recent - plateau):
        carriers = defaultdict(list)
        for fn in sorted(group.difference(FOCUS), key=lambda n: (-len(dates[n]), min(dates[n]), n)):
            carriers[fn[:2]].append(fn)
        for batch in zip_longest(*carriers.values()):
            leads.extend(fn for fn in batch if fn)
    leads = leads[:216]

    # One historical lookup per sweep. Distribute attempts over the last six
    # eligible days. Leave complete radar-only legs for spare slots. A
    # different leg on the same number is not coverage of this direction.
    gaps, rechecks = [], []
    candidates = [fn for fn in (*FOCUS, *leads) if fn in recent]
    if candidates:
        shift = today.toordinal() * 31 % len(candidates)
        candidates = candidates[shift:] + candidates[:shift]
    for turn in range(6):
        for i, fn in enumerate(candidates):
            age = 2 + (i + turn - today.toordinal()) % 6
            if age in available and age not in dates[fn]:
                queue = rechecks if sectors[fn] <= covered[fn, age] else gaps
                queue.append([fn, age])
                if len(gaps) == 144:
                    return leads, gaps
    return leads, (gaps + rechecks)[:144]


def recent_western_numbers(directory, today):
    return western_plan(directory, today)[0]


def regional_plan(directory, today, focus=(), gaps=(), *, index=None, airports=()):
    """Use repeated routes only to decide which dated airline records to request."""
    if not directory:
        return []
    reserved = {(flight_identity(fn), 1) for fn in focus}
    reserved.update((flight_identity(fn), age) for fn, age in gaps)
    timed = []
    available, regional, sparse, observed = set(), set(), set(), set()
    regional_hits = {}
    dates = defaultdict(set)
    for age in range(1, 8):
        day = (today - timedelta(days=age)).isoformat()
        try:
            rows = json.loads((directory / f"{day}.json").read_bytes())
            if not isinstance(rows, list) or not rows:
                continue
            reserved.update((flight_identity(r["flight_no"]), age) for r in rows
                            if r.get("source") == "airline_hna" and r.get("flight_date") == day)
            if index is not None:
                leads = western_feed.stopover_scores(rows, day, index, airports, CARRIERS)
                for number, score in leads.items():
                    if (number, age) not in reserved:
                        timed.append((score[:3], -age, score[3:], number))
            available.add(age)
            for row in rows:
                if (row.get("flight_date") != day
                        or row.get("source") not in RADAR | {"adsb_trace", "airline_hna"}):
                    continue
                number = flight_identity(row.get("flight_no"))
                if number[:2] not in CARRIERS or not FLIGHT.fullmatch(number):
                    continue
                observed.add((number, age))
                a, b = row.get("origin"), row.get("destination")
                if row.get("status") == PENDING or not (a and b):
                    sparse.add((number, age))
                elif (a != b and row.get("status") not in ("cancelled", "scheduled")
                      and row.get("actual_aircraft") not in (None, "", "UNKNOWN")):
                    dates[number, a, b].add(age)
                if normalize_aircraft_code(row.get("actual_aircraft")) not in REGIONAL_TYPES:
                    continue
                regional.add(number)
                if (number, age) not in reserved:
                    regional_hits[number, age] = None
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            continue
    # Include days with no radar points at all. The adjacent days must
    # support the same directed leg, never just the same flight number.
    scores = {}
    for (number, a, b), seen in dates.items():
        west = a in WEST and b in WEST
        if not west and number not in regional:
            continue
        for age in available - seen - {1}:
            job = number, age
            if job in reserved:
                continue
            if job in sparse:
                rank = 0
            elif {age - 1, age + 1} <= seen:
                rank = 1
            elif len(seen) >= 5:
                rank = 2
            else:
                continue
            score = (rank, number not in regional, not west, -len(seen), -age, number)
            scores[job] = min(score, scores.get(job, score))
    missing = sorted(scores, key=scores.get)
    pending = [job for job in regional_hits if job in sparse]
    other = [job for job in regional_hits if job[1] == 1]
    # A dated stopover can also be a regional hit or a repeated route.
    # Leave up to 24 slots for days with no radar contact at all.
    dark = [job for job in missing if job not in observed][:24]
    priority = [(number, -age) for _, age, _, number in sorted(timed)][:72]
    jobs = dict.fromkeys(pending + priority + missing + other)
    reserved_dark = set(dark)
    ordinary = [job for job in jobs if job not in reserved_dark][:144 - len(dark)]
    selected = reserved_dark.union(ordinary)
    return [list(job) for job in jobs if job in selected]


def query_pools(index, airports, focus=FOCUS):
    """Use standing data for discovery, including flights with no radar record."""
    carriers = {flight_no_to_callsign(c + "1234")[:-4]: c for c in CARRIERS}
    groups = [set(), set(), set(), set()]
    for cs, path in index.routes.items():
        airline = carriers.get(cs[:3])
        if not airline or not cs[3:].isdigit() or len(path) < 2 or not airports.issuperset(path):
            continue
        fn = airline + cs[3:]
        if fn in focus or not FLIGHT.fullmatch(fn):
            continue
        western = any(a in WEST and b in WEST for a, b in zip(path, path[1:]))
        if PLATEAU.intersection(path) or western:
            # Give shorter and infrequently observed regional legs a turn too.
            group = 0 if PLATEAU.intersection(path) else 1
        elif len(path) > 2:
            group = 2
        elif WEST.intersection(path):
            group = 3
        else:
            continue
        groups[group].add(fn)
    return [sorted(g) for g in groups]


def queries(now, state, pools, focus=FOCUS, gaps=(), regional=(), board=(), overnight=()):
    """Bounded rotation with checkpoints. Yesterday, recent gaps and same-day rechecks."""
    state = dict(state)
    out = []
    today = now.date()
    if state.get("day") != today.isoformat():
        state.update(day=today.isoformat(), focus=0, today=0, gap=0, regional=0, board=0, older=0, visited=[0]*4)
    state.setdefault("turn", 0)
    state["pos"] = list(state.get("pos", [0]*4))
    state["visited"] = list(state.get("visited", [0]*4))
    # Return a checkpoint per request so a blocked source does not skip the queue.
    def schedule(fn, age):
        job = (fn, (today - timedelta(days=age)).isoformat())
        if not any(job == prev for prev, _ in out):
            out.append((job, dict(state, pos=state["pos"].copy(), visited=state["visited"].copy())))

    current = focus[:24]
    if now.hour >= 13 and state["today"] < len(current) * 2:
        position = state["today"]
        if position < len(current) or now.hour >= 21:
            state["today"] += 1
            schedule(current[position % len(current)], 0)
    if state["focus"] < len(focus):
        start = state["focus"]
        for fn in focus[start:start+3]:
            state["focus"] += 1
            schedule(fn, 1)
    region = state.get("regional", 0)
    if region < len(regional):
        state["regional"] = region + 1
        schedule(*regional[region])
    # Stop repeating yesterday's small pools once covered. Keep the cursor
    # across days so a short day doesn't starve the tail of a large pool.
    cycle = [0, 1, 1, 1, 1, 1, 1, 2, 3]
    gap = state.get("gap", 0)
    limit = 9 if gap < len(gaps) else 10
    lead = state.get("board", 0)
    older = state.get("older", 0)
    night = now.hour < 2 and older < len(overnight)
    while len(out) < limit and (lead < len(board) or any(
            n < len(pool) for n, pool in zip(state["visited"], pools))):
        group = cycle[state["turn"] % len(cycle)]
        state["turn"] += 1
        # Use at most one broad slot, leaving the plateau and western slots intact.
        if group in (2, 3) and lead < len(board):
            state["board"] = lead + 1
            schedule(board[lead], 1)
            lead = len(board)
            continue
        if group in (2, 3) and night:
            state["older"] = older + 1
            schedule(*overnight[older])
            night = False
            continue
        pool = pools[group]
        if state["visited"][group] >= len(pool):
            continue
        position = state["pos"][group] % len(pool)
        state["pos"][group] = position + 1
        state["visited"][group] += 1
        schedule(pool[position], 1)
    if night and len(out) < limit:
        state["older"] = older + 1
        schedule(*overnight[older])
    if gap < len(gaps):
        state["gap"] = gap + 1
        schedule(*gaps[gap])
    return out


async def _hna_batch(client, state, plan, airports, tails, now, events):
    """Share the ten-flight budget with retries without losing unfinished jobs."""
    deferred = {key: due for key, due in state.get("deferred", {}).items()
                if key[-10:] >= str(now.date() - timedelta(days=10))}
    state["deferred"] = deferred
    retry = next((key for key, due in deferred.items() if due <= now.isoformat()), None)
    if retry and not any("/".join(job) == retry for job, _ in plan):
        plan = [(tuple(retry.split("/", 1)), None), *plan[:9]]
    if not plan:
        return
    await _response(client, "GET", HNA + ".do")
    failures = 0
    for (fn, target), checkpoint in plan:
        key = fn + "/" + target
        await asyncio.sleep(2)
        try:
            fresh = await hna_query(client, fn, target, airports, tails, now)
        except (httpx.TimeoutException, httpx.HTTPStatusError) as exc:
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code not in (502, 503, 504):
                raise
            if len(deferred) >= 12 and key not in deferred:
                raise
            deferred[key] = (now + timedelta(hours=1)).isoformat(timespec="seconds")
            if checkpoint is not None:
                state["cursor"] = checkpoint
            failures += 1
            if failures >= 2 or len(plan) == 1:
                raise
            continue
        failures = 0
        deferred.pop(key, None)
        if checkpoint is not None:
            state["cursor"] = checkpoint
        state["checked"] += 1
        events.extend(fresh)
        state["received"] += len(fresh)


async def fetch_batch(now, previous, airports, index, aircraft, directory=None):
    """Independent, sequential per-host reads. Failures never cancel radar or other boards."""
    old = previous.get("movement_feed") or {}
    stats = {}
    events, board = [], []
    day = now.date().isoformat()
    names = airport_names(airports)
    tails = tail_index(aircraft) if aircraft else {}

    overnight = None

    async def airline(client, state):
        if not index.routes or not aircraft:
            raise ValueError("No reference data")
        if not tails:
            raise ValueError("Empty aircraft index")
        cursor = state.get("cursor", {})
        if state.get("leads_day") != day or "gaps" not in state or "regional_jobs" not in state:
            leads, gaps = western_plan(directory, now.date())
            if state.get("leads_day") == day:
                # Preserve the position of a pre-upgrade checkpoint until midnight.
                leads = list(dict.fromkeys([*state.get("leads", []), *leads]))[:216]
            regional = regional_plan(directory, now.date(), (*FOCUS, *leads), gaps, index=index, airports=airports)
            state.update(leads_day=day, leads=leads, gaps=gaps, regional_jobs=regional, regional_version=3)
        elif state.get("regional_version") != 3:
            # Keep this morning's entire queue and its cursor on deployment.
            original = state["regional_jobs"]
            jobs = regional_plan(directory, now.date(), (*FOCUS, *state.get("leads", [])), state["gaps"],
                                 index=index, airports=airports)
            state.update(regional_jobs=(original + [job for job in jobs if job not in original])[:144],
                         regional_version=3)
        focus = FOCUS + tuple(state.get("leads", []))
        regional = state["regional_jobs"]
        dedicated = set(focus) | {n for n, age in regional if age == 1}
        pools = query_pools(index, airports, dedicated)
        # Freeze additions in discovery order. Only dates explicitly supplied by
        # yesterday's HAK board are eligible. A day change must not shift them.
        hak = old.get(haikou_feed.SOURCE) or {}
        direct = []
        if hak.get("day") == (now.date() - timedelta(days=1)).isoformat():
            covered = dedicated.union(*pools)
            direct = [fn for fn in hak.get("leads", []) if isinstance(fn, str)
                      and fn[:2] in CARRIERS and FLIGHT.fullmatch(fn) and fn not in covered]
        night = state.get("overnight", {})
        older = night.get("jobs", ()) if night.get("day") == day else ()
        plan = queries(now, dict(cursor), pools, focus, state["gaps"], regional, direct, older)
        await _hna_batch(client, state, plan, airports, tails, now, events)

    async def taizhou(client, state):
        # The rolling board removes completed operations shortly after landing.
        # Page two has future schedules, so always poll the first page.
        page = 1
        for direction in ("departure", "arrive"):
            if direction == "arrive":
                await asyncio.sleep(2)
            text = await _response(client, "GET", HYN + direction, params={"keys": "", "page": page})
            if 'class="timetable_item clearfix"' not in text:
                raise ValueError("Missing airport board")
            fresh = hyn_rows(text, direction, names, now)
            state["checked"] += 1
            events.extend(fresh)
            state["received"] += len(fresh)
        state["page"] = page

    async def chengdu(client, state):
        if state.get("day") != day:
            state.update(day=day, D=1, A=1, deferred={})
        state["matched"] = 0
        if now.hour == 0 and now.minute < 15:
            return
        deferred = dict(state.get("deferred", {}))
        state["deferred"] = deferred
        attempted = 0
        for direction in "DA":
            # A gateway failure on a particular page must not starve all later pages.
            retry = next((k for k, due in deferred.items()
                          if k[0] == direction and due <= now.isoformat()), None)
            page = int(retry[1:]) if retry else state.get(direction, 1)
            if not page:
                continue
            if attempted:
                await asyncio.sleep(2)
            attempted += 1
            try:
                text = await _response(client, "GET", CTU, params=dict(t=8, inout=direction,
                                       date=-1, etime="23:59", page=page))
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (502, 503, 504) or len(deferred) >= 6:
                    raise
                deferred[direction + str(page)] = (now + timedelta(hours=2)).isoformat(timespec="seconds")
                if not retry:
                    state[direction] = page + 1
                continue
            if datetime.now(BJT).date() != now.date():
                raise ValueError("Board date changed")
            fresh, more = ctu_page(text, direction, page, names)
            board.extend(fresh)
            state["checked"] += 1
            state["received"] += len(fresh)
            if retry:
                deferred.pop(retry)
                if not more and state.get(direction, 1) > page:
                    state[direction] = 0
            else:
                state[direction] = page + 1 if more else 0
        if attempted and not state["checked"]:
            raise ValueError("Airport temporarily unavailable")

    async def run(name, operation):
        nonlocal overnight
        state = dict(old.get(name) or {}, checked=0, received=0, written=0)
        if "overnight" in state:
            state["overnight"] = dict(state["overnight"])
        if name in ("airline_3u", "airline_cz", "airline_tv"):
            state.update(matched=0, awaiting=0)
        if name in ("airport_ctu", haikou_feed.SOURCE, xiamen_feed.SOURCE, hangzhou_feed.SOURCE):
            state["matched"] = 0
        stats[name] = state
        if state.get("retry_at", "") > now.isoformat():
            return
        state.pop("retry_at", None)
        state.pop("error", None)
        try:
            if (now.hour < 2 and name in {"airline_3u", "airline_tv", "airline_hna"}
                    and state.get("overnight", {}).get("day") != day and directory and tails):
                if overnight is None:
                    overnight = western_feed.overnight_jobs(now.date(), directory, index, airports, CARRIERS)
                state["overnight"] = dict(day=day, jobs=overnight[name], cursor=0, attempts=0)
            async with httpx.AsyncClient(headers=HEADERS, timeout=8, follow_redirects=True) as client:
                await asyncio.wait_for(operation(client, state), timeout=55)
            state["failures"] = 0
            if state["checked"]:
                state["last_ok"] = now.isoformat(timespec="seconds")
        except Exception as exc:
            response = getattr(exc, "response", None)
            status = getattr(response, "status_code", None)
            state["error"] = f"HTTP {status}" if status else type(exc).__name__
            state["failures"] = state.get("failures", 0) + 1
            delay = min(360, 10 * 2 ** min(state["failures"] - 1, 6))
            if status in (403, 429):
                delay = max(delay, 360)
                retry = response.headers.get("Retry-After", "")
                if retry.isdigit():
                    delay = max(delay, min(1440, int(retry)//60 + 1))
            state["retry_at"] = (now + timedelta(minutes=delay)).isoformat(timespec="seconds")

    async def western(name):
        async def lookup(client, state):
            await western_feed.collect(client, name, state, now, directory, index, airports, tails, events)
        await run(name, lookup)

    async def sanya(client, state):
        await sanya_feed.collect(client, state, now, airports, tails, events)

    async def haikou(client, state):
        await haikou_feed.collect(client, state, now, names, index, tails, directory, events, CARRIERS)

    async def xiamen(client, state):
        await xiamen_feed.collect(client, state, now, names, airports, index, tails, directory, events)

    async def hangzhou(client, state):
        await hangzhou_feed.collect(client, state, now, names, airports, index, tails, directory, events)

    if airports:
        extra = [run(xiamen_feed.SOURCE, xiamen)] if "XMN" in airports and directory else []
        if "HGH" in airports and directory:
            extra.append(run(hangzhou_feed.SOURCE, hangzhou))
        await asyncio.gather(*extra, run("airline_hna", airline), run("airport_hyn", taizhou),
                             run(sanya_feed.SOURCE, sanya),
                             run(haikou_feed.SOURCE, haikou),
                             run("airport_ctu", chengdu), western("airline_3u"),
                             western("airline_cz"), western("airline_tv"))
    else:
        stats = dict(old)
    return events, board, stats


def track_arrivals(now, previous, directory, batch, airports, aircraft, retention=30):
    """Cache validated movements and retry one service date per hour without network I/O."""
    events, _, stats = batch
    checks = [item for state in stats.values() for item in state.pop("checks", [])]
    connections = [item for state in stats.values() for item in state.pop("connections", [])]
    state = dict(previous.get("movement_review") or {})
    state.pop("error", None)
    hour = now.strftime("%Y-%m-%dT%H")
    try:
        history.store(directory.parent / "movements", checks, now, retention)
        if state.get("hour") != hour and airports and aircraft:
            age = state.get("age", 0) % 14 + 1
            day = str(now.date() - timedelta(days=age))
            state.update(hour=hour, age=age, day=day, matched=0)
            extra = western_feed.review_saved(directory, day, airports, tail_index(aircraft), now)
            events.extend(extra)
            state["matched"] = len(extra)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        # A damaged receipt must not block publication of real radar flights.
        state["error"] = type(exc).__name__
    # Isolate these receipts so an optional review cannot affect ordinary arrivals.
    try:
        folder = directory.parent / "connections"
        if connections or folder.is_dir():
            history.store(folder, connections, now, retention)
            if airports and aircraft and (connections or state.get("connection_hour") != hour):
                early = western_feed.review_connections(directory, now, airports, tail_index(aircraft), retention)
                events.extend(early)
                state.update(connection_hour=hour, connection_matches=len(early))
                state.pop("connection_error", None)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        state["connection_error"] = type(exc).__name__
    return state


def _actual_window(row):
    """Only use an airline's own, dated aircraft and both actual clocks."""
    if (row.get("source") not in {"airline_3u", "airline_tv", "airline_cz", "airline_hna"}
            or row.get("status") != "landed" or row.get("registration_source")
            or row.get("radar_captured_at") or row.get("split_registration")
            or not all(row.get(k) for k in ("flight_date", "origin", "destination",
                                            "registration", "icao_hex", "actual_aircraft", "callsign"))
            or row.get("callsign") != flight_no_to_callsign(row["flight_no"])
            or row.get("actual_aircraft") not in AIRCRAFT_TYPES):
        return None
    day = row["flight_date"]
    try:
        dep, arr = row["dep_time_actual"], row["arr_time_actual"]
        if not CLOCK.fullmatch(dep) or not CLOCK.fullmatch(arr):
            return None
        start, end = row.get("dep_date_actual"), row.get("arr_date_actual")
        if row["source"] == "airline_hna" and not start and not end:
            # Older HNA records give only clocks. Skip midnight ambiguity.
            sched = row["dep_time_sched"]
            if not CLOCK.fullmatch(sched):
                return None
            if datetime.fromisoformat(day + "T" + dep) < datetime.fromisoformat(day + "T" + sched) - timedelta(hours=2):
                return None
            start = end = day
        if start != day or end != day:
            return None
        takeoff = datetime.fromisoformat(day + "T" + dep).replace(tzinfo=BJT)
        landing = datetime.fromisoformat(day + "T" + arr).replace(tzinfo=BJT)
    except (TypeError, KeyError, ValueError):
        return None
    if timedelta(minutes=10) <= landing - takeoff <= timedelta(hours=10):
        return takeoff, landing


def _overlap(row, authorities):
    if (row.get("source") not in RADAR or row.get("status") not in (None, "", "observed")
            or row.get("capture_method") or row.get("prior_observations")
            or not row.get("origin") or not row.get("destination")):
        return None
    try:
        instant = datetime.fromisoformat(row["captured_at"])
        if not instant.tzinfo or instant.astimezone(BJT).date().isoformat() != row["flight_date"]:
            return None
        times = [instant]
        for t, source in row.get("radar_times") or ():
            if source not in RADAR or type(t) is not int:
                return None
            times.append(datetime.fromtimestamp(t, BJT))
    except (ValueError, KeyError, TypeError, OverflowError, OSError):
        return None
    hits = []
    for leg, (start, end) in authorities:
        if {row["origin"], row["destination"]} & {leg["origin"], leg["destination"]}:
            return None  # an adjacent or through leg is not a disjoint stale label
        if any(start <= point <= end for point in times):
            if not all(start + timedelta(minutes=2) <= point <= end - timedelta(minutes=2)
                       for point in times):
                return None
            if any(row.get(k) != leg[k] for k in ("callsign", "registration", "icao_hex", "actual_aircraft")):
                return None
            hits.append(leg)
    if len(hits) == 1:
        return hits[0]


def _corrected_overlap(row, candidates):
    """Recheck all fixes on a documented type correction, including the original report."""
    prior = row.get("prior_observations", [])
    if not isinstance(prior, list) or not row.get("registration") or not row.get("icao_hex"):
        return None
    current = {k: v for k, v in row.items() if k != "prior_observations"}
    identity = ("flight_date", "flight_no", "origin", "destination", "registration", "icao_hex", "callsign")
    match = None
    corrected = False
    for fix in (current, *prior):
        if (not isinstance(fix, dict) or any(fix.get(k) != row.get(k) for k in identity)
                or "prior_observations" in fix or fix.get("route_review") or fix.get("registration_source")
                or any(fix.get(k) for k in ("dep_time_actual", "arr_time_actual", "dep_time_sched"))
                or not isinstance(fix.get("actual_aircraft"), str)):
            return None
        correction = airframe_correction(fix["registration"], fix["icao_hex"],
                                         fix["actual_aircraft"], fix["flight_date"])
        if correction:
            corrected = True
            fix = dict(fix, actual_aircraft=correction[0])
        hit = _overlap(fix, candidates)
        if not hit or (match and hit is not match):
            return None
        expected = hit["actual_aircraft"], hit.get("model_url")
        if correction and correction != expected:
            return None
        if fix.get("model_source") or fix.get("model_url"):
            if fix.get("model_source") != "airframe_reference" or fix.get("model_url") != expected[1]:
                return None
        match = hit
    return match if corrected else None


def _stopover_overlap(row, legs, receipts):
    """The airline establishes the route. The radar fix identifies only the aircraft."""
    if len(receipts) != 2 or row.get("source") not in RADAR:
        return None
    day, fn = row["flight_date"], row["flight_no"]
    first, second = sorted(receipts, key=lambda r: r[4])
    airports = {first[1], first[2], second[2]}
    if (first[2] != second[1] or len(airports) != 3
            or {row.get("origin"), row.get("destination")} & airports
            or not any({r[1], r[2]} <= WEST for r in receipts)
            or any(r[4][:10] != day or r[5][:10] != day for r in receipts)
            or not timedelta(minutes=15) <= (datetime.fromisoformat(second[4])
                                              - datetime.fromisoformat(first[5])) <= timedelta(hours=4)):
        return None
    candidates, corrected = [], []
    for leg in legs:
        if (leg.get("status") != "landed" or leg.get("split_registration")
                or leg.get("callsign") != flight_no_to_callsign(fn)
                or leg.get("model_source") not in ("tar1090", "airframe_reference")
                or leg.get("actual_aircraft") not in AIRCRAFT_TYPES
                or not leg.get("icao_hex") or not leg.get("registration")
                or leg.get("dep_date_actual") != day or leg.get("arr_date_actual") != day):
            continue
        for _, a, b, sched, off, on, _, tail in receipts:
            if ((a, b) == (leg["origin"], leg["destination"]) and not tail
                    and (sched[11:16], off[11:16], on[11:16]) ==
                    (leg.get("dep_time_sched"), leg.get("dep_time_actual"), leg.get("arr_time_actual"))):
                target = corrected if leg["model_source"] == "airframe_reference" else candidates
                target.append((leg, (datetime.fromisoformat(off), datetime.fromisoformat(on))))
    match = _overlap(row, candidates)
    if not match and corrected:
        match = _corrected_overlap(row, corrected)
    if match and any(fix.get("source") == match.get("registration_source")
                     and fix.get("captured_at") == match.get("radar_captured_at")
                     for _, fix in western_feed.radar_index([row]).get(flight_identity(fn), ())):
        return match


def isolate_stale_routes(rows, arrivals=()):
    """Retain each raw fix. Only disprove its route during a different confirmed flight."""
    from backend.flight_legs import remember

    by_flight = defaultdict(list)
    receipts, stopovers = defaultdict(set), defaultdict(list)
    for item in arrivals:
        if item[0][:2] in {"CZ", "TV"}:
            receipts[item[3][:10], item[0]].add(item)
    for row in rows:
        if window := _actual_window(row):
            by_flight[row["flight_date"], row["flight_no"]].append((row, window))
        elif (receipts and row.get("registration_source") in RADAR
              and row.get("source") == "airline_" + row["flight_no"][:2].lower()):
            key = row.get("flight_date"), row["flight_no"]
            if key in receipts:
                stopovers[key].append(row)
    if not by_flight and not stopovers:
        return rows
    result = list(rows)
    for i, row in enumerate(rows):
        key = row.get("flight_date"), row["flight_no"]
        options = by_flight.get(key)
        leg = _overlap(row, options) if options else None
        if not options and key in stopovers:
            leg = _stopover_overlap(row, stopovers[key], receipts[key])
        if leg:
            review = "airline_overlap" if options else "stopover_overlap"
            result[i] = remember(dict(row, status=PENDING, route_review=review,
                                      confirmed_origin=leg["origin"],
                                      confirmed_destination=leg["destination"]), row)
    return result


def reconcile(now, directory, current, index, batch, retention=30):
    """Update only affected days. Never synthesize a missing historical snapshot."""
    from backend.flight_legs import mark_unresolved, apply_evidence, EVIDENCE
    from backend.services.cloud_git import read_rows, save_rows

    events, board, stats = batch
    today, yesterday = now.date().isoformat(), (now.date() - timedelta(days=1)).isoformat()
    grouped = defaultdict(list)
    for event in events:
        grouped[event["flight_date"]].append(event)
    if board:
        grouped.setdefault(yesterday, [])
    grouped.setdefault(today, [])
    changed = Counter()
    for day, observations in sorted(grouped.items()):
        path = directory / f"{day}.json"
        if day == today:
            rows = current
        elif (day < today and path.exists() and
              (retention <= 0 or day >= (now.date() - timedelta(days=retention)).isoformat())):
            rows = read_rows(path.read_bytes(), day)
        else:
            continue
        if day == yesterday and board:
            ctu = ctu_rows(board, rows, index, now)
            observations.extend(ctu)
            stats["airport_ctu"]["matched"] = len(ctu)
        updated = apply_evidence(mark_unresolved(rows, index), observations)
        arrivals = ()
        if any(e.get("source") in {"airline_cz", "airline_tv"} and e.get("registration_source") in RADAR
               for e in observations):
            try:
                _, arrivals = history.read_day(directory.parent / "movements", day)
            except (ValueError, OSError):
                pass  # Never invalidate a route without the independent receipts.
        updated = isolate_stale_routes(updated, arrivals)
        if rows == updated:
            continue
        for i, row in enumerate(updated):
            if row.get("source") in EVIDENCE and (i >= len(rows) or rows[i] != row):
                changed[row["source"]] += 1
        if day == today:
            current = updated
        else:
            save_rows(path, sorted(updated, key=lambda r: (r["flight_no"], r.get("origin", ""))))
    for source, state in stats.items():
        state["written"] = changed[source]
    return current, stats
