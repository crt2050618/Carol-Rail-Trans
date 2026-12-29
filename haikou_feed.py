"""Haikou Meilan domestic movements joined to independently identified radar sightings."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import re

from backend.aviation_ref import AIRCRAFT_TYPES, flight_identity, flight_no_to_callsign
from backend.flight_legs import PENDING, RADAR, distance, observed
from backend.services.cloud_git import read_rows
from western_feed import radar_index

SITE = "https://www.mlairport.com/mljc/"
SOURCE = "airport_hak"
BJT = timezone(timedelta(hours=8))
CLOCK = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")
FLIGHT = re.compile(r"[A-Z0-9]{2}\d{1,4}[A-Z]?")


def terminal_rows(data, day, direction, page):
    """The combined arrival list repeats both terminals and has a different page count."""
    if (not isinstance(data, dict) or data.get("success") is not True or data.get("currentDate") != day
            or not isinstance(data.get("resMap"), dict) or direction not in ("cf", "dd") or page < 1):
        raise ValueError("Unconfirmed HAK board")
    prefix = "takeFlightT" if direction == "cf" else "langFlightT"
    items = []
    last = 0
    for terminal in ("1", "2"):
        key = "taket" + terminal
        count = data.get(key + "TotalCount")
        pages = data.get(key + "TotalPage")
        if (type(count) is not int or type(pages) is not int or not 0 <= count <= 500
                or pages != (count + 9) // 10):
            raise ValueError("Unconfirmed HAK pagination")
        last = max(last, pages)
        if page > pages:
            continue
        rows = data["resMap"].get(prefix + terminal + "List")
        if (data.get(key + "PageNo") != page or not isinstance(rows, list)
                or len(rows) != min(10, count - (page-1)*10)
                or any(not isinstance(r, dict) or r.get("flightTerminalId") != "0" + terminal for r in rows)):
            raise ValueError("Wrong HAK terminal, page or length")
        items.extend(rows)
    if page > last:
        raise ValueError("No HAK terminal on requested page")
    return items, page < last


def movements(items, direction, names):
    """Only the operating number, actual time and airport immediately before/after HAK."""
    departure = direction == "cf"
    suffix = "TakeOffTime" if departure else "LandingTime"
    status = "已起飞" if departure else "已到达"
    result = set()
    for item in items:
        fn = item.get("flightIdentity")
        actual, scheduled = (item.get(k + suffix) for k in ("actual", "scheduled"))
        place = item.get("routeIataNextAirport" if departure else "iataPreviousAirport")
        if (not isinstance(fn, str) or not FLIGHT.fullmatch(fn) or item.get("operationStatus") != ""
                or item.get("flightStatusName") != status or item.get("flightStatus") != "Z"
                or not isinstance(place, str) or not names.get(place) or names[place] == "HAK"
                or not all(isinstance(t, str) and CLOCK.fullmatch(t) for t in (actual, scheduled))):
            continue
        # The board has minute precision only. Do not infer a previous or next service day.
        t, s = (int(x[:2]) * 60 + int(x[3:]) for x in (actual, scheduled))
        if not -120 <= t-s <= 360 or (not departure and min(t, s) < 360):
            continue
        a, b = ("HAK", names[place]) if departure else (names[place], "HAK")
        result.add((fn, a, b, scheduled, actual))
    return sorted(result)


def match(items, day, rows, index, tails, now):
    """The aircraft must have been seen on this leg, not merely on a later segment."""
    flights = radar_index(rows)
    matches = defaultdict(dict)
    for fn, a, b, scheduled, actual in items:
        cs = flight_no_to_callsign(fn)
        path = index.itinerary(cs) or ()
        if (len(path) != len(set(path)) or (a, b) not in zip(path, path[1:])
                or not index.positions.get(a) or not index.positions.get(b)):
            continue
        departure = a == "HAK"
        event = datetime.fromisoformat(day + "T" + actual).replace(tzinfo=BJT)
        km = distance(index.positions[a], index.positions[b])
        # Stay close to the reporting end. For through flights use an interval
        # shorter than a fast jet traversing this segment, never the entire trip.
        span = timedelta(hours=min(2.0, km / (1000 if len(path) > 2 else 650)))
        candidates = {}
        for when, sighting in flights.get(flight_identity(fn), ()):
            delta = when - event if departure else event - when
            if (sighting.get("callsign") != cs or sighting.get("flight_date") != day
                    or sighting.get("source") not in RADAR or when.astimezone(BJT).date() != event.date()
                    or not timedelta(minutes=2) <= delta <= span):
                continue
            reg, model = sighting["registration"], sighting.get("actual_aircraft")
            tail = tails.get(reg)
            pair = sighting.get("origin"), sighting.get("destination")
            if (not tail or tail[0] != model or tail[1] != sighting.get("icao_hex")
                    or model not in AIRCRAFT_TYPES or
                    (sighting.get("status") != PENDING and all(pair) and pair != (a, b))):
                candidates.clear()
                break
            candidates.setdefault(reg, sighting)
        if len(candidates) != 1:
            continue
        reg, hit = next(iter(candidates.items()))
        extra = (dict(dep_time_sched=scheduled, dep_time_actual=actual, dep_date_actual=day, status="departed")
                 if departure else dict(arr_time_sched=scheduled, arr_time_actual=actual,
                                        arr_date_actual=day, status="landed"))
        row = observed(fn, day, a, b, hit["actual_aircraft"], SOURCE, now, reg, hit["icao_hex"],
                       model_source=hit["source"], radar_captured_at=hit["captured_at"], **extra)
        matches[(flight_identity(fn), a)][(b, actual, reg)] = row
    return [next(iter(g.values())) for g in matches.values() if len(g) == 1]


async def collect(client, state, now, names, index, tails, directory, events, carriers=()):
    """Alternate directions one terminal page per run. Resume exactly on failures."""
    if now.hour < 2 or not directory or not tails or "HAK" not in index.positions:
        return
    day = (now.date() - timedelta(days=1)).isoformat()
    path = directory / (day + ".json")
    if not path.is_file():
        return
    if state.get("day") != day:
        state.update(day=day, cf=1, dd=1, direction="cf", leads=[])
    direction = state["direction"]
    other = "dd" if direction == "cf" else "cf"
    if not state.get(direction):
        direction = other
    page = state.get(direction)
    if not page:
        return
    state["direction"] = "dd" if direction == "cf" else "cf"
    response = await client.post(
        SITE + "flight_data_" + direction + ".jspx", follow_redirects=False,
        headers={"Referer": SITE + direction + "hb/"},
        data=dict(page=100, currentDate=day, flightIdentity="", timeCode="", nowTimeFlag=0,
                  flightStatus="", pageNo=page, pageSize=10))
    response.raise_for_status()
    if len(response.content) > 500000:
        raise ValueError("Oversized HAK response")
    entries, more = terminal_rows(response.json(), day, direction, page)
    items = movements(entries, direction, names)
    rows = read_rows(path.read_bytes(), day) if items else []
    hits = match(items, day, rows, index, tails, now)
    # Numbers only, for a dated airline query. The board alone has no aircraft.
    if carriers and items:
        known = {(flight_identity(row["flight_no"]), row.get("origin"), row.get("destination"))
                 for pool in (rows, hits) for row in pool if row.get("status") != PENDING
                 and row.get("actual_aircraft") in AIRCRAFT_TYPES}
        leads = list(state.get("leads", []))
        for fn, a, b, _, _ in items:
            if fn[:2] in carriers and (flight_identity(fn), a, b) not in known and fn not in leads:
                leads.append(fn)
        state["leads"] = leads[:144]
    events.extend(hits)
    state[direction] = page + 1 if more else 0
    state.update(checked=1, received=len(items), matched=len(hits))
