"""Xiamen Gaoqi public board. Only a dated actual movement plus radar identifies a leg."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from html import unescape
import re

from backend.aviation_ref import (AIRCRAFT_TYPES, flight_identity, flight_no_to_callsign,
                                  get_airline_info)
from backend.flight_legs import PENDING, RADAR, distance, observed
from backend.services.cloud_git import read_rows
from western_feed import radar_index

SOURCE = "airport_xmn"
BOARDS = {"arr": "https://www.xiamenairport.com.cn/hbxx/hbxx-lkdd.aspx",
          "dep": "https://www.xiamenairport.com.cn/hbxx/hbxx.aspx"}
BJT = timezone(timedelta(hours=8))
NUMBER = re.compile(r"[0-9A-Z]{2}[0-9]{3,4}")
CLOCK = re.compile(r"(?:[01]?\d|2[0-3]):[0-5]\d")
CARRIERS = {"MU": "东方航空", "CZ": "南方航空", "KN": "中国联合航空", "JD": "北京首都航空"}


def _plain(value):
    return " ".join(unescape(re.sub(r"<[^>]*>", "", value)).split())


def board_page(text, direction, page, now):
    """Fail closed when the date, direction, paging or visible column layout changes."""
    stamp = re.search(r"数据刷新时间[:：]\s*(20\d\d/\d{1,2}/\d{1,2} \d{1,2}:\d\d:\d\d)", text)
    pages = re.search(r"第(\d+)/(\d+)页", text)
    if (not stamp or not pages or direction not in BOARDS or int(pages[1]) != page
            or not 1 <= page <= int(pages[2]) <= 30):
        raise ValueError("Unconfirmed XMN page")
    when = datetime.strptime(stamp[1], "%Y/%m/%d %H:%M:%S").replace(tzinfo=BJT)
    if when.date() != now.date() or not -120 <= (now - when).total_seconds() <= 900:
        raise ValueError("Stale XMN board")
    header = "航班号航空公司航站楼经停" + ("目的" if direction == "dep" else "始发")
    header += "预计起飞实际起飞预计降落实际降落状态登机口"
    head, sep, rows = text.partition("实际降落")
    if not sep or header not in _plain(head[-1200:] + sep + rows[:350]).replace(" ", ""):
        raise ValueError("Unexpected XMN columns")
    entries = []
    for item in re.findall(r"<li\b[^>]*>(.*?)</li>", rows, re.S):
        fields = [_plain(cell) for cell in re.findall(r"<a(?:\s[^>]*)?>(.*?)</a>", item, re.S)]
        if fields and NUMBER.fullmatch(fields[0]):
            if len(fields) != 11:
                raise ValueError("Unexpected XMN flight layout")
            entries.append(fields)
    if not 1 <= len(entries) <= 24:
        raise ValueError("Unconfirmed XMN flight list")
    return when, entries, page < int(pages[2])


def _airport(value, names, airports):
    label = re.sub(r"[()（）]", "", value).strip().removesuffix(",")
    # Some stops are given as IATA codes rather than names. Multiple stops
    # and ambiguous cities must never collapse into a guessed airport.
    code = label if re.fullmatch("[A-Z]{3}", label) else names.get(label)
    if code and len(code) == 3 and code in airports and code != "XMN":
        return code


def _actual(value, stamp):
    if not CLOCK.fullmatch(value):
        return None
    hr, minute = map(int, value.split(":"))
    when = stamp.replace(hour=hr, minute=minute, second=0, microsecond=0)
    if 4 <= hr and when <= stamp:
        return when


def movements(entries, direction, stamp, names, airports, index):
    """Emit only the confirmed sector adjacent to XMN. Never join the two outer endpoints."""
    departure = direction == "dep"
    confirmed = "起飞" if departure else "到达"
    result = set()
    for fn, airline, _, via, endpoint, _, off, _, on, status, _ in entries:
        if status != confirmed or not NUMBER.fullmatch(fn):
            continue
        operator = airline.removesuffix("有限责任公司").removesuffix("公司")
        if operator not in {get_airline_info(fn[:2])["name_zh"], CARRIERS.get(fn[:2])}:
            continue
        outer = _airport(endpoint, names, airports)
        other = _airport(via, names, airports) if via else outer
        if not other or not outer or (via and other == outer):
            continue
        a, b = ("XMN", other) if departure else (other, "XMN")
        start, end = _actual(off, stamp), _actual(on, stamp)
        # Reject wraps around midnight. Times for the other end of a
        # stopover belong to a different leg, never use them as bounds.
        event = start if departure else end
        if (not event or event.hour < 5 or (off and not start) or (on and not end)
                or (start and end and not timedelta(minutes=12) <= end - start <= timedelta(hours=7))):
            continue
        if not index.positions.get(a) or not index.positions.get(b):
            continue
        cs = flight_no_to_callsign(fn)
        if not cs:
            continue
        route = index.itinerary(cs)
        if via:
            full = ("XMN", other, outer) if departure else (outer, other, "XMN")
            if (not route or len(route) != len(set(route))
                    or full not in zip(route, route[1:], route[2:])):
                continue
            start, end = (event, None) if departure else (None, event)
        elif route is not None:
            if tuple(route) != (a, b):
                continue
        elif not (start and end):
            continue
        if start and end:
            km = distance(index.positions[a], index.positions[b])
            if km > (end-start).total_seconds() / 3600 * 1150:
                continue
        result.add((fn, a, b, start.strftime("%H:%M") if start else "",
                    end.strftime("%H:%M") if end else "", bool(via)))
    return sorted(result)


def match(items, day, rows, index, tails, now, *, source=SOURCE):
    """Do not carry a registration through a stop. Validate the exact observed time and airframe."""
    history = radar_index(rows)
    matches = defaultdict(dict)
    for fn, a, b, off, on, via in items:
        cs = flight_no_to_callsign(fn)
        event = datetime.fromisoformat(day + "T" + (off or on)).replace(tzinfo=BJT)
        start = event if off else None
        end = datetime.fromisoformat(day + "T" + on).replace(tzinfo=BJT) if on else None
        if not index.positions.get(a) or not index.positions.get(b) or max(event, end or event) > now:
            continue
        km = distance(index.positions[a], index.positions[b])
        span = timedelta(hours=min(2.0, km / (1000 if via else 650)))
        near = timedelta(minutes=2)
        earliest = start + near if start else end - span
        latest = end - near if end else start + span
        candidates = {}
        for when, hit in history.get(flight_identity(fn), ()):
            if (hit.get("source") not in RADAR or hit.get("callsign") != cs
                    or hit.get("flight_date") != day or when.astimezone(BJT).date() != event.date()
                    or not earliest <= when <= min(now, latest)):
                continue
            reg = hit["registration"]
            model = hit.get("actual_aircraft")
            pair = hit.get("origin"), hit.get("destination")
            if (model not in AIRCRAFT_TYPES or tails.get(reg) != (model, hit.get("icao_hex"))
                    or (all(pair) and pair != (a, b) and hit.get("status") != PENDING)):
                candidates.clear()
                break
            candidates.setdefault(reg, hit)
        if len(candidates) != 1:
            continue
        reg, hit = next(iter(candidates.items()))
        times = {}
        if start:
            times.update(dep_date_actual=day, dep_time_actual=off)
        if end:
            times.update(arr_date_actual=day, arr_time_actual=on)
        row = observed(fn, day, a, b, hit["actual_aircraft"], source, now, reg, hit["icao_hex"],
                       model_source=hit["source"], radar_captured_at=hit["captured_at"],
                       status="landed" if end else "departed", **times)
        matches[(flight_identity(fn), a)][(b, off, on, reg)] = row
    return [next(iter(group.values())) for group in matches.values() if len(group) == 1]


async def collect(client, state, now, names, airports, index, tails, directory, events):
    """One page per sweep. Revisit departures briefly while the radar file catches up."""
    if now.hour < 7 or not tails or not directory or "XMN" not in index.positions:
        return
    day = now.date().isoformat()
    if state.get("day") != day:
        state.update(day=day, direction="dep", dep=1, arr=1, pending=[])
    if state.get("next_read", "") > now.isoformat():
        return
    direction = state["direction"]
    page = state[direction]
    response = await client.get(BOARDS[direction], params={"page": page}, follow_redirects=False)
    response.raise_for_status()
    if len(response.content) > 350000:
        raise ValueError("Oversized XMN board")
    stamp, entries, more = board_page(response.content.decode("utf-8"), direction, page, now)
    items = movements(entries, direction, stamp, names, airports, index)
    # The live board can drift as flights are added. Merge re-observations by
    # their leg key only after validating the newly served page.
    queue = {tuple(item[:3]): tuple(item) for item in state.get("pending", [])}
    latest = defaultdict(set)
    for item in items:
        latest[item[:3]].add(item)
    for key, values in latest.items():
        queue.pop(key, None)
        if len(values) == 1:
            queue[key] = next(iter(values))
    path = directory / (day + ".json")
    rows = read_rows(path.read_bytes(), day) if queue and path.is_file() else []
    hits = match(queue.values(), day, rows, index, tails, now)
    for row in hits:
        queue.pop((row["flight_no"], row["origin"], row["destination"]), None)
    events.extend(hits)
    cutoff = (now - timedelta(hours=3)).strftime("%H:%M")
    state["pending"] = [list(item) for item in queue.values() if (item[4] or item[3]) >= cutoff][-128:]
    state[direction] = page + 1 if more else 1
    state.update(checked=1, received=len(items), matched=len(hits),
                 direction="arr" if direction == "dep" else "dep",
                 next_read=(now + timedelta(minutes=8)).isoformat(timespec="seconds"))
