"""Split live mainland stopovers only after two independent timed position fixes."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import math
import re

from archive_regional import segment
from backend.aviation_ref import (AIRCRAFT_TYPES, flight_identity,
                                  flight_no_to_callsign, matching_airframe, normalize_registration)
from backend.flight_legs import PENDING, RADAR, apply_evidence, distance, merge_radar_times, observed
from global_feed import freighter, operator
from radar_buffer import BJT

SOURCE = "radar_segment"
PROVIDERS = {"adsb_lol", "adsb_fi"}
MAX_CHECKPOINTS = 240
MAX_GAP = 22 * 60


def _numeric(*values):
    return all(type(v) in (float, int) and abs(v) <= 10**12 and math.isfinite(v) for v in values)


def _eligible(ac, now):
    stamp, seen, age = (ac.get(k) for k in ("snapshot_time", "seen_sec", "seen_pos"))
    nic = ac.get("nic")
    if (ac.get("source") not in PROVIDERS or ac.get("position_type") != "adsb_icao"
            or not _numeric(stamp, seen, age, nic) or not 5 <= nic <= 11
            or not 0 <= seen <= 45 or not 0 <= age <= 45 or abs(stamp - now.timestamp()) > 180):
        return None
    values = [ac.get(k) for k in ("lat", "lon", "alt_baro", "ground_speed", "track")]
    if not _numeric(*values):
        return None
    return [ac.get("callsign"), ac.get("hex"), normalize_registration(ac.get("registration")),
            ac.get("aircraft_icao"), ac["source"], int(stamp - age), round(values[0], 3),
            round(values[1], 3), *values[2:]]


def timed_western_sample(ac, aircraft, now):
    """An exact in-flight instant, never an assignment from a standing route."""
    cs = ac.get("callsign") or ""
    if not re.fullmatch(r"(CSN|TBA)[0-9]{3,4}", cs):
        return None
    fix = _eligible(ac, now)
    if not fix:
        return None
    _, hx, reg, model, source, epoch, y, x, alt, speed, _ = fix
    if (not (18 <= y <= 54 and 72 <= x <= 115 and 275 <= alt <= 49000 and 70 <= speed <= 760)
            or not re.fullmatch(r"B-[0-9][0-9A-Z]{3}", reg)
            or not re.fullmatch(r"[0-9A-F]{6}", hx or "") or hx in {"000000", "FFFFFF"}
            or model not in AIRCRAFT_TYPES or freighter(cs, model)
            or not matching_airframe(aircraft.get(hx), reg, hx, model)):
        return None
    at = datetime.fromtimestamp(epoch, BJT)
    if at.date() != now.date() or flight_no_to_callsign(flight_identity(cs)) != cs:
        return None
    return observed(flight_identity(cs), at.date().isoformat(), "", "", model,
                    source, at, reg, hx, status=PENDING)


def preserve_western_samples(records, samples):
    """Keep different airframes separate, even on a shared stopover callsign."""
    if not samples:
        return 0
    calls = {s["callsign"] for s in samples}
    by_aircraft = {}
    fields = ("flight_date", "callsign", "registration", "icao_hex", "actual_aircraft")

    def identity(r):
        return tuple(r.get(k) for k in fields)

    for key, r in records.items():
        if r.get("source") in RADAR and r.get("callsign") in calls:
            by_aircraft[identity(r)] = key

    changed = 0
    for sample in samples:
        blank = sample["flight_no"] + "|"
        key = by_aircraft.get(identity(sample), blank)
        original = records.get(key)
        if not original:
            value = sample
            by_aircraft[identity(sample)] = key
        elif original.get("source") not in RADAR:
            continue
        elif identity(original) == identity(sample):
            value = merge_radar_times(original, sample)
        else:
            # A second tail on an unassigned flight is evidence for the
            # airline window only. Never replace the first observation.
            if original.get("status") != PENDING or original.get("callsign") != sample["callsign"]:
                continue
            history = list(original.get("prior_observations", []))
            for i, old in enumerate(history):
                if old.get("source") in RADAR and identity(old) == identity(sample):
                    history[i] = merge_radar_times(old, sample)
                    break
            else:
                history.append(sample)
            value = dict(original, prior_observations=history)
        if original != value:
            records[key] = value
            changed += 1
    return changed


def _route(fix, index, airports, aircraft, now):
    if not isinstance(fix, list) or len(fix) != 11:
        return None
    cs, hx, reg, ac, source, epoch = fix[:6]
    if (not all(isinstance(v, str) for v in fix[:5]) or source not in PROVIDERS
            or not re.fullmatch(r"[A-Z]{3}[0-9]{3,4}", cs) or not operator(cs)
            or flight_no_to_callsign(flight_identity(cs)) != cs
            or not re.fullmatch(r"B-[0-9][0-9A-Z]{3}", reg)
            or not re.fullmatch(r"[0-9A-F]{6}", hx) or hx in {"000000", "FFFFFF"}
            or ac not in AIRCRAFT_TYPES or freighter(cs, ac)
            or type(epoch) is not int
            or not -180 <= int(now.timestamp()) - epoch <= MAX_GAP + 240
            or datetime.fromtimestamp(epoch, BJT).date() != now.date()
            or datetime.fromtimestamp(epoch, BJT).hour < 5):
        return None
    path = index.itinerary(cs)
    if (not path or not 3 <= len(path) <= 4 or len(path) != len(set(path))
            or not set(path) <= airports or any(code not in index.positions for code in path)
            or not matching_airframe(aircraft.get(hx), reg, hx, ac)):
        return None
    return path


def _checkpoint(ac, index, airports, aircraft, now):
    fix = _eligible(ac, now)
    path = _route(fix, index, airports, aircraft, now)
    if not path:
        return None
    # Exclude both a direct overflight and any other plausible sector.
    pair = segment(fix[5:], path, fix[3], index.positions)
    if not pair:
        return None
    a, b = pair
    point = fix[6:8]
    # Don't publish a position or store a track. The next sweep needs only
    # rounded distances along the candidate route and the speed in knots.
    return [*fix[:6], a, b, round(distance(point, index.positions[a])),
            round(distance(point, index.positions[b])), round(fix[9]), "-".join(path)]


def _restore(fix, index, airports, aircraft, now):
    if not isinstance(fix, list) or len(fix) != 12:
        return False
    path = _route(fix[:11], index, airports, aircraft, now)
    if not path or fix[11] != "-".join(path):
        return False
    a, b, away, left, speed = fix[6:11]
    if (not all(type(v) is int and 0 <= v <= 20000 for v in (away, left, speed))
            or not 70 <= speed <= 760
            or (a, b) not in zip(path, path[1:])):
        return False
    km = distance(index.positions[a], index.positions[b])
    return (min(away, left) >= 6 and max(away, left) <= 1.015 * km + 1
            and -1 <= away + left - km <= min(190, 8 + .055 * km) + 1)


def _progress(first, second):
    elapsed = second[5] - first[5]
    if not 180 <= elapsed <= MAX_GAP:
        return False
    expected = (first[10] + second[10]) / 2 * elapsed * 1.852 / 3600
    # Both endpoints must agree with the direction and distance travelled.
    return all(max(16, .70 * expected) <= km <= 1.28 * expected
               for km in (second[8] - first[8], first[9] - second[9]))


def _unresolved(rows, fix, day):
    cs, hx, reg, model = fix[:4]
    return all(r.get("source") in RADAR and r.get("flight_date") == day
               and (r.get("status") == PENDING or not (r.get("origin") or r.get("destination")))
               and (r.get("callsign"), r.get("icao_hex"), r.get("registration"),
                    r.get("actual_aircraft")) == (cs, hx, reg, model) for r in rows)


def _event(first, second):
    cs, hx, reg, model, _, epoch, a, b = first[:8]
    start = datetime.fromtimestamp(epoch, BJT)
    end = datetime.fromtimestamp(second[5], BJT)
    return observed(flight_identity(cs), start.date().isoformat(), a, b, model, SOURCE,
                    start, reg, hx, confirmed_at=end.isoformat(timespec="seconds"),
                    status="observed", radar_times=[[f[5], f[4]] for f in (first, second)])


def supplement(samples, rows, yesterday, index, airports, aircraft, now, previous):
    """Resolve one unassigned domestic stopover leg. Never extrapolate the onward leg."""
    day = now.date().isoformat()
    empty = {"checkpoints": [], "added": 0}
    if now.hour < 5 or not airports or not aircraft:
        return rows, empty
    saved = previous.get("checkpoints") if isinstance(previous, dict) else None
    prior, fresh = {}, {}
    blocked = set()
    if isinstance(saved, list) and len(saved) <= MAX_CHECKPOINTS:
        for fix in saved:
            if _restore(fix, index, airports, aircraft, now):
                if fix[0] in prior:
                    blocked.add(fix[0])
                prior[fix[0]] = fix

    identities = {}
    for ac in samples:
        cs = ac.get("callsign")
        if not isinstance(cs, str):
            continue
        identity = (ac.get("hex"), ac.get("registration"), ac.get("aircraft_icao"))
        if identities.setdefault(cs, identity) != identity:
            blocked.add(cs)
        fix = _checkpoint(ac, index, airports, aircraft, now)
        if not fix:
            continue
        old = fresh.get(cs)
        if old and old[6:8] != fix[6:8]:
            blocked.add(cs)
        # Concurrent feeds / overlapping search circles count as a single fix.
        if not old or fix[5] > old[5]:
            fresh[cs] = fix

    # A miss is tolerable for one sweep. A sighting with no unique
    # segment breaks continuity, even when the aircraft is unchanged.
    blocked.update(identities.keys() - fresh.keys())
    calls = (prior.keys() | fresh.keys()) - blocked
    if not calls:
        return rows, empty
    numbers = {flight_identity(cs) for cs in calls}
    existing = defaultdict(list)
    for r in rows:
        if r.get("callsign") in calls or r.get("flight_no") in numbers:
            number = flight_identity(r["flight_no"])
            if r.get("callsign") in calls and number != flight_identity(r["callsign"]):
                blocked.add(r["callsign"])
            existing[number].append(r)
    overnight = set()
    for r in yesterday:
        if r.get("callsign") in calls and r.get("captured_at"):
            try:
                age = now - datetime.fromisoformat(r["captured_at"])
                if age.total_seconds() >= 9 * 3600 + MAX_GAP:
                    continue
            except (ValueError, TypeError):
                pass
            overnight.add((r["callsign"], r.get("registration"), r.get("origin"), r.get("destination")))

    pending, events = [], []
    for cs in sorted(calls - blocked):
        first, latest = prior.get(cs), fresh.get(cs)
        fix = latest or first
        if ((cs, fix[2], *fix[6:8]) in overnight
                or not _unresolved(existing[flight_identity(cs)], fix, day)):
            continue
        if first and latest and first[:4] == latest[:4] and first[6:8] == latest[6:8]:
            if _progress(first, latest):
                events.append(_event(first, latest))
                continue
            if latest[5] - first[5] < 180:
                fix = first
        if now.timestamp() - fix[5] <= MAX_GAP:
            pending.append(fix)
    pending.sort(key=lambda f: -f[5])
    return apply_evidence(rows, events), {"checkpoints": pending[:MAX_CHECKPOINTS], "added": len(events)}
