"""Identify a missing aircraft on an already documented CZ/TV western leg.

One targeted public-API check, never an airport/route feed or a table download.
The carrier owns the flight number, airports and actual times. Only the aircraft
match and its attribution link leave this module. See AIRCRAFT_SOURCES.md.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import re

import httpx

from backend import cz_context, movement_history
from backend.aviation_ref import airframe_correction, flight_identity, flight_no_to_callsign
from backend.flight_legs import PENDING, RADAR
from backend.services.cloud_git import read_rows
import western_feed as west
import western_tracks

API = "https://asemanjoo.ir/api/search/history"
LIMIT = 80
MAX_DAILY = 72
UTC = timezone.utc
MINUTE = timedelta(minutes=1)


@dataclass(frozen=True)
class Interval:
    first: datetime
    last: datetime
    tail: str
    model: str
    link_id: int


class IncompleteResult(ValueError):
    """One query has incomplete evidence. Do not let it starve other arrivals."""


def query(legs):
    """Bound to the UTC dates of a single callsign's missing, completed sectors."""
    number, = {leg.number for leg in legs}
    if not re.fullmatch(r"(?:CZ|TV)[1-9][0-9]{2,3}", number):
        raise ValueError("Not a supported commercial flight")
    start = min(leg.departed for leg in legs).astimezone(UTC) - 40 * MINUTE
    end = max(leg.landed for leg in legs).astimezone(UTC) + 30 * MINUTE
    return {"q": flight_no_to_callsign(number), "from": str(start.date()),
            "to": str(end.date() + timedelta(days=1)), "limit": LIMIT}


def parse(data, params):
    """Fail closed on a partial or mismatched search. Ignore all route/track fields."""
    if (not isinstance(data, dict) or data.get("query") != params["q"]
            or any(data.get(k) != params[k] + "T00:00:00" for k in ("from", "to"))
            or not isinstance(data.get("flights"), list) or len(data["flights"]) >= LIMIT):
        raise ValueError("Incomplete callsign result")
    items = {}
    for row in data["flights"]:
        if not isinstance(row, dict) or not isinstance(row.get("callsign"), str):
            raise ValueError("Invalid callsign record")
        if row["callsign"].strip() != params["q"]:
            continue  # search can also return flights with suffixes
        first, last = (datetime.fromisoformat(row[k]) for k in ("first_seen", "last_seen"))
        uid = row["flight_id"]
        if (not first.tzinfo or not last.tzinfo or first > last
                or type(uid) is not int or not 0 < uid < 10**16):
            raise ValueError("Invalid observation")
        # Even a missing reg must be kept as a potential conflicting observation.
        hit = Interval(first, last, row.get("reg") or "", row.get("aircraft_type") or "", uid)
        if items.setdefault(uid, hit) != hit:
            raise ValueError("Inconsistent observation")
    return list(items.values())


async def fetch(client, legs):
    params = query(legs)
    async with client.stream("GET", API, params=params) as response:
        response.raise_for_status()
        if response.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            raise ValueError("Expected JSON")
        buf = bytearray()
        async for chunk in response.aiter_bytes():
            if len(buf) + len(chunk) > 192 * 1024:
                raise ValueError("Unexpected response size")
            buf.extend(chunk)
    data = json.loads(buf)
    try:
        return parse(data, params)
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        raise IncompleteResult("Unusable aircraft interval") from exc


def unique(leg, intervals, now):
    return _one_interval(leg, intervals, now, max_loss=8)


def _one_interval(leg, intervals, now, *, max_loss):
    # Never stitch together fragments or attribute a through flight to both legs.
    hits = [x for x in intervals if x.first <= leg.landed and x.last >= leg.departed]
    if len(hits) != 1 or leg.landed > now - 30 * MINUTE:
        return None
    hit = hits[0]
    covered = min(leg.landed, hit.last) - max(leg.departed, hit.first)
    if (hit.last > now or not isinstance(hit.tail, str) or not re.fullmatch(r"B-[0-9][A-Z0-9]{3}", hit.tail)
            or not -8 * MINUTE <= leg.departed - hit.first <= 40 * MINUTE
            or not -max_loss * MINUTE <= hit.last - leg.landed <= 25 * MINUTE
            or covered < max(20 * MINUTE, (leg.landed - leg.departed) * 0.8)):
        return None
    return hit


def confirm(leg, hit, tails, now):
    indexed = tails.get(hit.tail)
    if not indexed or not re.fullmatch(r"[0-9A-F]{6}", indexed[1]):
        return None
    event = west.identify(replace(leg, registration=hit.tail), {}, tails, now)
    if not event or not isinstance(hit.model, str) or not hit.model:
        return None
    corrected = airframe_correction(hit.tail, indexed[1], hit.model, leg.day)
    if event["actual_aircraft"] != (corrected[0] if corrected else hit.model):
        return None
    event.update(source="verified_history", movement_source=leg.source,
                 registration_source="asemanjoo", registration_observation="callsign_interval",
                 evidence_url=f"https://asemanjoo.ir/en/flight/{hit.link_id}",
                 crosscheck_url=(west.CZ + "/cn/status/" if leg.source == "airline_cz"
                                 else west.TV + "/stdair/homepage"))
    return event


def _key(leg):
    return leg.day, leg.number, leg.origin


def _snapshot(directory, day, current, now):
    if day == str(now.date()):
        return current
    path = directory / (day + ".json")
    return read_rows(path.read_bytes(), day) if path.is_file() else None


def _type_only(row, leg):
    """A confirmed type without an aircraft ID, on this exact airline leg."""
    source = row.get("source")
    if source == "trip_history":
        if row.get("movement_source") != leg.source:
            return False
    elif source == leg.source == "airline_cz":
        # The carrier already proved the type. Only enrich a plain board
        # receipt, never replace another attribution or a disputed identifier.
        if any(row.get(k) for k in ("evidence_url", "crosscheck_url", "movement_source",
                                    "radar_captured_at", "split_registration", "route_review")):
            return False
    else:
        return False
    return (row.get("model_source") == source and row.get("status") == "landed"
            and not any(row.get(k) for k in ("registration", "icao_hex", "prior_observations",
                                              "registration_source", "registration_observation"))
            and row.get("flight_no") == leg.number and row.get("flight_date") == leg.day
            and row.get("callsign") == flight_no_to_callsign(leg.number)
            and row.get("actual_aircraft") in west.AIRCRAFT_TYPES
            and row.get("origin") == leg.origin and row.get("destination") == leg.destination
            and row.get("dep_date_actual") == str(leg.departed.date())
            and row.get("arr_date_actual") == str(leg.landed.date())
            and row.get("dep_time_sched") == leg.scheduled.strftime("%H:%M")
            and row.get("dep_time_actual") == leg.departed.strftime("%H:%M")
            and row.get("arr_time_actual") == leg.landed.strftime("%H:%M"))


def gaps(directory, current, airports, events, now, retention, *, type_only=None, settling=None,
         arrivals=None):
    """Only missing west-west legs. A protected row or an in-flight update wins."""
    groups = defaultdict(list)
    queued = {(r["flight_date"], flight_identity(r["flight_no"]), r["origin"]) for r in events}
    for age in range(min(15, retention if retention > 0 else 15) + 1):
        day = str(now.date() - timedelta(days=age))
        legs = [leg for leg in western_tracks.receipts(directory, day, airports, now, include_fresh=True)
                if leg.origin in west.WEST and leg.destination in west.WEST
                and re.fullmatch(r"(?:CZ|TV)[1-9][0-9]{2,3}", leg.number)]
        if arrivals is not None and age <= 7:
            arrivals.extend(legs)
        legs = [leg for leg in legs if _key(leg) not in queued]
        if not legs:
            continue
        rows = _snapshot(directory, day, current, now)
        if rows is None:
            continue
        occupied = defaultdict(list)
        origins = {leg.origin for leg in legs}
        for r in rows:
            if r.get("origin") not in origins:
                continue
            if r.get("source") in RADAR and r.get("status") == PENDING:
                continue  # original radar fix stays in prior_observations
            occupied[flight_identity(r["flight_no"]), r.get("origin")].append(r)
        for leg in legs:
            rows_for_leg = occupied.get((leg.number, leg.origin))
            if leg.landed > now - 30 * MINUTE:
                if settling is not None and not rows_for_leg:
                    settling.add(leg.number)
                continue
            if not rows_for_leg:
                groups[leg.number].append(leg)
            elif type_only is not None and len(rows_for_leg) == 1 and _type_only(rows_for_leg[0], leg):
                type_only[leg] = rows_for_leg[0]
    return groups


def conflicts(leg, event, rows):
    """Veto a second in-air identity, or an aircraft identified elsewhere at this time."""
    tail, hx = event["registration"], event["icao_hex"]
    lo, hi = leg.departed + 2 * MINUTE, leg.landed - 2 * MINUTE
    for row in rows:
        for r in (row, *row.get("prior_observations", ())):
            same_tail = r.get("registration") == tail or r.get("icao_hex") == hx
            if not same_tail and r.get("callsign") != event["callsign"]:
                continue
            if _type_only(r, leg) and r.get("actual_aircraft") == event["actual_aircraft"]:
                continue
            if r.get("status") == "landed" and all(r.get(k) for k in (
                "dep_date_actual", "dep_time_actual", "arr_date_actual", "arr_time_actual"
            )):
                off, on = (datetime.fromisoformat(r[k + "_date_actual"] + "T" + r[k + "_time_actual"])
                           .replace(tzinfo=west.BJT) for k in ("dep", "arr"))
                if off <= hi and on >= lo:
                    return True
            if r.get("source") not in RADAR | {"adsb_trace", "radar_segment"}:
                continue
            for number, fixes in west.radar_index([dict(r, prior_observations=[])]).items():
                if not any(lo <= when <= hi for when, _ in fixes):
                    continue
                if (number != leg.number or r.get("registration") != tail
                        or r.get("icao_hex") and r["icao_hex"].upper() != hx):
                    return True
                model = r.get("actual_aircraft")
                correction = airframe_correction(tail, hx, model, leg.day)
                if (correction[0] if correction else model) not in (None, "", "UNKNOWN", event["actual_aircraft"]):
                    return True
    return False


def _before_stop(leg, intervals, directory, airports, tails, now):
    """A long first leg can lose reception on descent. Require two distinct IDs."""
    if (not airports or leg.source != "airline_tv"
            or leg.origin not in west.WEST or leg.destination not in west.WEST):
        return None
    hit = _one_interval(leg, intervals, now, max_loss=15)
    if (not hit or hit.first > leg.departed or hit.last >= leg.landed - 8 * MINUTE
            or hit.last - leg.departed < max(90 * MINUTE, (leg.landed - leg.departed) * 0.85)):
        return None
    route = [r for r in western_tracks.receipts(directory, leg.day, airports, now)
             if r.number == leg.number]
    if len(route) != 2 or leg not in route:
        return None
    onward, = (r for r in route if r != leg)
    if (onward.origin != leg.destination or onward.destination == leg.origin
            or not 25 * MINUTE <= onward.departed - leg.landed <= 120 * MINUTE
            or not str(leg.departed.date()) == leg.day == str(onward.landed.date())):
        return None
    second = unique(onward, intervals, now)
    if (not second or hit.link_id == second.link_id or second.first <= leg.landed
            or second.tail != hit.tail or second.model != hit.model):
        return None
    event = confirm(leg, hit, tails, now)
    other = confirm(onward, second, tails, now)
    if not event or not other:
        return None
    event.update(registration_observation="onward_crosscheck",
                 observation_checks=[other["evidence_url"]],
                 aircraft_crosschecks=["/".join((leg.day, leg.number, onward.origin, onward.destination))])
    return event, onward, second


def _verified_onward(onward, interval, rows, events, tails, now):
    """Require the saved airline leg AND reproduce its in-flight fix from raw radar."""
    related = [r for r in rows if r.get("flight_no") == onward.number]
    matches = [r for r in related if r.get("origin") == onward.origin]
    if len(matches) != 1 or matches[0].get("prior_observations") or matches[0].get("route_review"):
        return False
    saved = matches[0]
    sightings = west.radar_index(related)
    radar = west.identify(onward, sightings, tails, now)
    if (not radar or radar.get("registration_source") not in RADAR
            or radar["registration"] != interval.tail
            or any(saved.get(k) != radar.get(k) for k in (
                "source", "flight_date", "callsign", "destination", "status", "dep_date_actual",
                "arr_date_actual", "dep_time_actual", "arr_time_actual", "registration", "icao_hex",
                "actual_aircraft", "registration_source", "radar_captured_at"))):
        return False
    at = datetime.fromisoformat(radar["radar_captured_at"])
    return (interval.first <= at <= interval.last
            and any(t == at and fix.get("icao_hex") == radar["icao_hex"]
                    and fix.get("registration") == interval.tail
                    and fix.get("callsign") == radar["callsign"]
                    for t, fix in sightings[onward.number])
            and not conflicts(onward, radar, (r for r in rows if r is not saved))
            and not conflicts(onward, radar, events))


def matches(legs, intervals, directory, current, events, tails, now, *, type_only=None, airports=None):
    # A type-only record cannot select a query, widen its dates or consume a slot.
    # Reuse an interval only for the same number inside the already requested dates.
    if not legs:
        return []
    if type_only:
        params = query(legs)
        extra = [leg for leg, row in type_only.items() if leg.number == legs[0].number
                 and _type_only(row, leg)
                 and params["from"] <= str(leg.departed.astimezone(UTC).date())
                 and str(leg.landed.astimezone(UTC).date()) < params["to"]]
        legs = [*legs, *extra]
    possible, pending, connections = {}, defaultdict(list), {}
    for leg in legs:
        hit = unique(leg, intervals, now)
        base = type_only.get(leg) if type_only else None
        if hit is None:
            check = None if base else _before_stop(leg, intervals, directory, airports, tails, now)
            if check:
                possible[leg], onward, second = check
                connections[leg] = onward, second
            continue
        event = confirm(leg, hit, tails, now)
        if event and (not base or event["actual_aircraft"] == base["actual_aircraft"]):
            if base and base["source"] == leg.source:
                # The aircraft interval supplies only the registration. Keep
                # the higher-priority carrier model, clocks and any layout note.
                event = dict(base, **{k: event[k] for k in (
                    "registration", "icao_hex", "captured_at", "movement_source",
                    "registration_source", "registration_observation", "evidence_url", "crosscheck_url"
                )})
            possible[leg] = event
            if leg.source == "airline_cz":
                pending[leg.number].append(movement_history.compact(leg.day, west.receipt(leg)[:6]))
    # A unanimous local fleet sample is only a veto, never an identification.
    sample = cz_context.context([directory.parent], pending, str(now.date()))
    blocked = set()
    days = defaultdict(list)
    for leg, event in possible.items():
        ctx = sample.get("/".join((leg.number, leg.day, leg.origin, leg.destination)))
        if (ctx and ctx[1] != event["actual_aircraft"]
                or any(other != leg and other.departed < leg.landed and leg.departed < other.landed
                       for other in legs)):
            blocked.add(leg)
            continue
        for day in {leg.day, str(leg.departed.date()), str(leg.landed.date())}:
            days[day].append(leg)
    for day, group in days.items():
        rows = _snapshot(directory, day, current, now)
        for leg in group:
            event = possible[leg]
            if rows is None or conflicts(leg, event, rows) or conflicts(leg, event, events):
                blocked.add(leg)
            elif leg in connections and not _verified_onward(*connections[leg], rows, events, tails, now):
                blocked.add(leg)
    return [event for leg, event in possible.items() if leg not in blocked]


def budget(now):
    """Pace the same 72 calls across a Beijing day, including the late bank."""
    minute = now.hour * 60 + now.minute
    # Clear overnight arrivals first. Keep half for 09:24–23:24, releasing
    # one every 24 minutes. Unused slots carry forward within the same day.
    return min(MAX_DAILY, MAX_DAILY // 2 + max(0, minute - 9 * 60) // 24)


def _sectors(legs):
    # Flight number is the parent key. Never checkpoint any aircraft or API fields.
    return sorted({leg.day + "/" + leg.origin + leg.destination for leg in legs})


def _upcoming(feeds, arrivals, now):
    """Ordering hints only. Reuse today's carrier watch and already read receipts."""
    today = str(now.date())
    minute = now.hour * 60 + now.minute
    landed = {(leg.number, leg.origin + leg.destination) for leg in arrivals if leg.day == today}
    upcoming = set()
    planned = set()
    cancelled = set()
    for source in ("airline_cz", "airline_tv"):
        try:
            watch = feeds.get(source, {}).get("today_watch", {})
            if watch.get("day") != today:
                continue
            for pair, rows in watch.get("departures", {}).items():
                for fn, off, at in rows:
                    departed = datetime.fromisoformat(off)
                    if (fn.startswith(source[-2:].upper()) and (fn, pair) not in landed
                            and departed.date() == now.date()
                            and now - timedelta(hours=6) < departed <= datetime.fromisoformat(at) <= now):
                        upcoming.add(fn)
            for pair, rows in watch.get("cancellations", {}).items():
                cancelled.update((fn, pair) for fn, _, _ in rows)
            for key in ("pending", "earlier"):
                planned.update((source, pair) for at, pair in watch.get(key, ())
                               if minute - 30 <= at <= minute + 360)
        except (AttributeError, TypeError, ValueError, OverflowError):
            # A malformed optional watch must not suppress the regular queue.
            return set()
    recurring = defaultdict(set)
    for leg in arrivals:
        pair = leg.origin + leg.destination
        key = leg.number, pair
        if key in landed or key in cancelled or (leg.source, pair) not in planned:
            continue
        age = (now.date() - leg.scheduled.date()).days
        offset = leg.landed + timedelta(days=age) - now
        if 1 <= age <= 7 and -60 * MINUTE <= offset <= 300 * MINUTE:
            recurring[key].add(leg.day)
    return upcoming | {fn for (fn, _), days in recurring.items() if len(days) >= 2}


def choose(groups, seen, now, used, *, reviewed=None, upcoming=(), retention=15):
    """Prefer expiring gaps, leaving regular checks for newly landed legs."""
    candidates = []
    stamp = int(now.timestamp())
    # In the paced half, one in three instead of one in six: an hour or so
    # between fresh checks even if a large historical backlog remains.
    cadence = 6 if used < MAX_DAILY // 2 else 3
    recent = (used + 1) % cadence == 0
    combine = used % cadence == 0 and now.hour < 23
    today = str(now.date())
    horizon = min(15, retention if retention > 0 else 15)
    urgent = str(now.date() - timedelta(days=max(0, horizon - 1)))
    for fn, legs in groups.items():
        latest = max(int(leg.landed.timestamp()) for leg in legs)
        if fn in seen:
            when, last = seen[fn]
            # Revisit only on new arrivals or once after a very fresh miss.
            if stamp - when < 16 * 3600:
                continue
            # A carrier can confirm the earlier leg days after the later one.
            # A shrinking set (e.g. another source filled a gap) is not new work.
            if (latest <= last and when - last > 3 * 3600
                    and (reviewed is None or fn not in reviewed
                         or set(_sectors(legs)).issubset(reviewed[fn]))):
                continue
        oldest = min(leg.day for leg in legs)
        # One slot per cycle can cover both today and older dates together.
        # Give the last two service days in retention their normal priority.
        # A likely arrival can yield to other work, never lose the only slot.
        current = any(leg.day == today for leg in legs)
        wait = now.hour < 23 and oldest > urgent and not current and fn in upcoming
        combined = combine and current and oldest < today
        ordinary = combine and oldest > urgent and not combined
        candidates.append((wait, ordinary, -latest if recent else oldest, -len(legs), fn))
    if candidates:
        return min(candidates)[-1]


def _retry(now, response, failures):
    resume = now + timedelta(hours=min(12, 2 ** min(4, failures - 1)))
    if response is None:
        return resume
    if response.status_code in (401, 403, 429):
        resume = max(resume, now + timedelta(days=1))
    value = response.headers.get("Retry-After", "").strip()
    if value:
        try:
            advised = (now + timedelta(seconds=int(value)) if value.isdecimal()
                       else parsedate_to_datetime(value))
            resume = max(resume, advised.astimezone(west.BJT))
        except (ValueError, TypeError, OverflowError, OSError):
            resume = max(resume, now + timedelta(days=1))
    return resume


async def review(now, state, directory, current, airports, tails, events, retention, *, feeds=None):
    """At most one short public API request. No requests without missing arrivals."""
    track = state.setdefault("airframe_history", {})
    stamp = int(now.timestamp())
    today = str(now.date())
    if track.get("day") != today:
        track.update(day=today, used=0, added=0, tails_added=0)
    if (not airports or not tails or track["used"] >= budget(now)
            or track.get("retry_at", "") > now.isoformat()
            or stamp - track.get("last_check", 0) < 8 * 60):
        return
    track.update(last_check=stamp, matched=0)
    seen = {key: value for key, value in track.get("seen", {}).items()
            if stamp - value[0] < 17 * 86400}
    track["seen"] = seen
    paused = {fn: until for fn, until in track.get("paused", {}).items() if until > stamp}
    track["paused"] = paused
    type_only, settling, arrivals = {}, set(), []
    groups = gaps(directory, current, airports, events, now, retention,
                  type_only=type_only, settling=settling, arrivals=arrivals)
    # Seed old checkpoints conservatively. A deployment must not start a
    # second sweep of every previously checked number. Expire both together.
    previous = track.get("reviewed", {})
    reviewed = {fn: previous[fn] if fn in previous else _sectors(groups.get(fn, ()))
                for fn in seen}
    track["reviewed"] = reviewed
    # An older gap can occupy the same callsign's 16-hour cooldown minutes
    # before a new arrival is eligible. Let another number use this turn.
    # Keep the last hour available for gaps that could expire at midnight.
    hold = settling.intersection(groups) if now.hour < 23 else set()
    track["waiting_for_arrival"] = len(hold)
    upcoming = _upcoming(feeds or {}, arrivals, now)
    fn = choose({k: v for k, v in groups.items() if k not in paused and k not in hold},
                seen, now, track["used"], reviewed=reviewed, upcoming=upcoming, retention=retention)
    track["waiting"] = sum(map(len, groups.values()))
    if not fn:
        return
    legs = groups[fn]
    track.update(used=track["used"] + 1, number=fn, last_try=now.isoformat(timespec="seconds"))
    try:
        headers = {"Accept": "application/json", "User-Agent":
                   "AeroPattern/1.0 noncommercial aircraft check (+https://github.com/crt2050618/Carol-Rail-Trans)"}
        async with httpx.AsyncClient(headers=headers, timeout=8, follow_redirects=False) as client:
            intervals = await fetch(client, legs)
        result = matches(legs, intervals, directory, current, events, tails, now,
                         type_only=type_only, airports=airports)
    except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError) as exc:
        response = getattr(exc, "response", None)
        failures = track.get("failures", 0) + 1
        retry_at = _retry(now, response, failures)
        if isinstance(exc, IncompleteResult):
            paused[fn] = stamp + 86400
            if failures == 1:
                retry_at = now + 8 * MINUTE  # next normal sweep, a different number only
        track.update(error=f"HTTP {response.status_code}" if response is not None else type(exc).__name__,
                     failures=failures, retry_at=retry_at.isoformat(timespec="seconds"))
        return
    seen[fn] = [stamp, max(int(leg.landed.timestamp()) for leg in legs)]
    reviewed[fn] = _sectors(legs)
    events.extend(result)
    missing_keys = {_key(leg) for leg in legs}
    filled = sum((r["flight_date"], r["flight_no"], r["origin"]) in missing_keys for r in result)
    track.update(matched=filled, added=track.get("added", 0) + filled,
                 tails_added=track.get("tails_added", 0) + len(result) - filled,
                 last_ok=now.isoformat(timespec="seconds"), failures=0)
    track.pop("retry_at", None)
    track.pop("error", None)
