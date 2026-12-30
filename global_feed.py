"""Additional airborne route observations from the existing ADSB.lol feed.

An operating callsign and standing route alone are insufficient. Match an
airborne position and direction, without storing tracks or claiming a landing.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from math import atan2, cos, degrees, isfinite, radians, sin
import re

from backend.aviation_ref import (
    AIRCRAFT_TYPES, ICAO_OPERATORS, REGIONAL_TYPES, SHARED_OPERATORS, airframe_correction,
    flight_identity, flight_no_to_callsign, matching_airframe,
    get_airline_info, normalize_aircraft_code, normalize_flight_no, normalize_registration,
)
from backend.flight_legs import RADAR, distance
from backend.services.collector import is_china_related

# Exclude known parcel/cargo operators and unidentifiable or non-airline calls.
FREIGHT = frozenset("""
FDX UPS GTI ABW CKS PAC CLX ICL BOX DHL DHK DHX BCS GEC ABX ATN NCA NPT SQC WGN AJT
CJT TAY ICV AZG MNB MPH SRR FPO AEG SRN SAR CFS AMF WIG SNC
CSS CYZ AHK CKK CAO JDL HTK CTJ HLF CNW HKC LHA CSG HYT
""".split())

# Conservative acceptance windows for passenger operations, not performance
# specifications. Transponder and registry databases can share stale mappings.
LIGHT = frozenset("BN2P BN2T DHC2 DH2T DHC3 DH3T".split())
COMMUTER = frozenset("C402 C404 C408 P212 SW4 C212 JS31 E110".split()) | LIGHT
SHORT_HAUL = frozenset("C208 DHC6 Y12 Y12F D228 L410 B190 JS32 JS41 SF34 E120".split()) | COMMUTER


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def bearing(a, b):
    lat, target = radians(a[0]), radians(b[0])
    delta = radians(b[1] - a[1])
    return degrees(atan2(sin(delta) * cos(target),
                         cos(lat)*sin(target) - sin(lat)*cos(target)*cos(delta))) % 360


def on_route(ac, start, end):
    """Reject stale positions, ground traffic and geographically unlikely routes."""
    seen, pos_age = ac.get("seen_sec"), ac.get("seen_pos")
    return (_number(seen) and _number(pos_age) and 0 <= seen <= 45 and 0 <= pos_age <= 45
            and fits_leg(ac, start, end))


def fits_leg(ac, start, end):
    """Geometry shared by live fixes and dated archive points."""
    if len(start) != 3 or len(end) != 3:
        return False
    lat, lon, track = (ac.get(k) for k in ("lat", "lon", "track"))
    alt, speed = ac.get("alt_baro"), ac.get("ground_speed")
    if (not all(map(_number, (lat, lon, track, alt, speed, *start, *end)))
            or not (-90 <= lat <= 90 and -180 <= lon <= 180 and 0 <= track <= 360)
            or not all(-90 <= point[0] <= 90 and -180 <= point[1] <= 180 for point in (start, end))
            or not (300 <= alt <= 49000 and 70 < speed <= 760)):
        return False
    current = (lat, lon)
    km = distance(start, end)
    flown, left = distance(start, current), distance(current, end)
    # Real routes bend. Keep tolerance narrow for short feeder flights.
    if (not 45 <= km <= 18500 or min(flown, left) < min(15, 0.15*km)
            or max(flown, left) > km*1.015 or flown+left-km > min(190, 8+0.055*km)):
        return False
    if min(flown, left) < 45:
        elevation = start[2] if flown < left else end[2]
        if not 300 <= alt-elevation <= 18000:
            return False
    # Compare the inbound and outbound great-circle tangents at the fix,
    # which also works across longitude 180 and on polar routes.
    return (abs((track-bearing(current, end)+180) % 360 - 180) <= 40
            and abs((track-bearing(current, start)) % 360 - 180) <= 50)


def operator(cs):
    if (not re.fullmatch(r"[A-Z]{3}[0-9]{1,4}[A-Z]{0,2}", cs) or cs[:3] in FREIGHT
            or not re.search("[1-9]", cs)):
        return None
    # Guard reused or conflicting entries in the world airline reference.
    if cs[:3] in ICAO_OPERATORS:
        return cs[:3]
    if cs[:3] in SHARED_OPERATORS:
        return SHARED_OPERATORS[cs[:3]]
    prefix = normalize_flight_no(cs[:3] + "1234")
    if (len(prefix) != 6 or prefix[:2].isdigit()
            or flight_no_to_callsign(prefix) != cs[:3] + "1234"):
        return None
    return prefix[:2]


def freighter(cs, model):
    """Fleet-specific exclusions. B77L can denote a passenger 777-200LR elsewhere."""
    prefix = cs[:3]
    return (prefix in FREIGHT
            or prefix in {"CAL", "EVA"} and model == "B77L"
            or prefix in {"CAL", "EVA", "CPA"} and model in {"B744", "B748"})


def plausible_model(model, altitude, speed, km):
    if model in LIGHT:
        return altitude <= 16000 and speed <= 230 and km <= 850
    if model in {"C208", "DHC6", "Y12", "Y12F", "C402", "C404", "C408", "P212", "C212"}:
        return altitude <= 25000 and speed <= 300 and km <= 1200
    return model not in SHORT_HAUL or (altitude <= 30000 and speed <= 420 and km <= 1650)


def verified_fallback(ac, route, positions):
    """A static ADSBdb answer is only a lead until a live fix supports it."""
    a, b = route.get("origin"), route.get("destination")
    if not a or not b or a == b or a not in positions or b not in positions:
        return {}
    start, end = positions[a], positions[b]
    if not on_route(ac, start, end):
        return {}
    if not plausible_model(ac.get("aircraft_icao"), ac["alt_baro"], ac["ground_speed"], distance(start, end)):
        return {}
    return route


def unpadded_route(cs, index, model):
    """A candidate only. Require the actual aircraft and geometry at both callers.

    Keep VRS lookup exact for non-positional consumers, in particular the
    radar buffer. Never remove a technical suffix or bypass an explicit conflict.
    """
    match = re.fullmatch(r"([A-Z]{3})0([0-9]{1,3})", cs)
    if (not match or not operator(cs) or freighter(cs, model)
            or index.itinerary(cs) is not None):
        return None
    prefix, num = match[1], match[2].lstrip("0")
    if not num or flight_no_to_callsign(flight_identity(cs)) != prefix + num:
        return None
    route = index.itinerary(prefix + num)
    if (not route or len(route) != 2 or route[0] == route[1]
            or any(len(code) != 3 or code not in index.positions for code in route)):
        return None
    for width in range(len(num) + 1, 5):
        other = index.itinerary(prefix + num.zfill(width))
        if other is not None and other != route:
            return None
    km = distance(index.positions[route[0]], index.positions[route[1]])
    # Some old registry labels put turboprops on transpacific flights.
    if (model in REGIONAL_TYPES and km > 4000
            or model in {"AT46", "AT72", "AT75", "AT76", "DH8A", "DH8B", "DH8C", "DH8D"} and km > 2200):
        return None
    return route


def candidate(ac, index, mainland, aircraft, now):
    cs = ac.get("callsign") or ""
    reg = normalize_registration(ac.get("registration"))
    hx = ac.get("hex") or ""
    model = ac.get("aircraft_icao")
    if (ac.get("source") != "adsb_lol" or model not in AIRCRAFT_TYPES
            or not re.fullmatch("[0-9A-F]{6}", hx) or hx in ("000000", "FFFFFF")
            or not re.fullmatch(r"[A-Z0-9]{1,4}-?[A-Z0-9]{2,6}", reg)
            or reg in ("UNKNOWN", "NONE", "NULL", "NIL")):
        return None
    stamp = ac.get("snapshot_time")
    if not _number(stamp) or abs(stamp-now.timestamp()) > 180:
        return None
    observed = datetime.fromtimestamp(stamp, now.tzinfo)
    if observed.date() != now.date():
        return None
    airline = operator(cs)
    route = index.lookup(cs)
    padded = not route
    hit = aircraft.get(hx)
    if padded:
        route = unpadded_route(cs, index, model)
        if not route or set(route) <= mainland or not matching_airframe(hit, reg, hx, model):
            return None
    elif is_china_related(cs, reg, icao_hex=hx) or mainland.intersection(route):
        return None
    if (not airline or freighter(cs, model)
            or not all(re.fullmatch("[A-Z]{3}", code) and code in index.positions for code in route)):
        return None
    a, b = route
    if a == b or not on_route(ac, index.positions[a], index.positions[b]):
        return None
    if model in COMMUTER and hit != (reg, model):
        return None
    if hit:
        known_reg, known_model = hit
        known_reg = normalize_registration(known_reg)
        if known_reg and known_reg != reg:
            return None
        if known_model:
            variant = normalize_aircraft_code(known_model)
            if variant not in (model, "UNKNOWN") and not matching_airframe((known_reg, variant), reg, hx, model):
                return None
    extra = {"route_evidence": "padded_callsign"} if padded else {}
    correction = airframe_correction(reg, hx, model, observed.date().isoformat())
    if correction:
        extra.update(model_source="airframe_reference", reported_aircraft=model, model_url=correction[1])
        model = correction[0]
    if not plausible_model(model, ac["alt_baro"], ac["ground_speed"],
                           distance(index.positions[a], index.positions[b])):
        return None
    # Keep suffixes. An operating identifier is not a marketing flight number.
    return dict(flight_no=flight_identity(cs), callsign=cs, airline_iata=airline,
                airline_name=get_airline_info(airline)["name_zh"], origin=a, destination=b,
                actual_aircraft=model, registration=reg, icao_hex=hx, source="adsb_lol",
                status="observed", capture_method="global", flight_date=now.date().isoformat(),
                captured_at=observed.isoformat(timespec="seconds"), **extra)


def observation_call(cs):
    """Use numeric padding equivalence only to reject a duplicate observation."""
    match = re.fullmatch(r"([A-Z]{3})0([0-9]{1,3})", cs or "")
    return match[1] + str(int(match[2])) if match else cs


def continuing(row, old, index, now):
    """Do not count one overnight crossing twice just because BJT rolled over."""
    if (not old or observation_call(row["callsign"]) != observation_call(old.get("callsign"))
            or any(row[k] != old.get(k) for k in ("registration", "origin", "destination"))):
        return False
    try:
        age = (now - datetime.fromisoformat(old["captured_at"])).total_seconds()/3600
    except (ValueError, TypeError, KeyError):
        return False
    km = distance(index.positions[row["origin"]], index.positions[row["destination"]])
    return 0 < age <= min(20, 1 + km/550)


def supplement(planes, rows, yesterday, index, mainland, aircraft, now):
    """Append only new keys after domestic recovery. No extra API or cache lookups."""
    stats = dict(checked=len(planes), matched=0, added=0, regional=0, overnight=0)
    if not mainland or not planes or not index.positions or not aircraft:
        return [], stats
    seen = {}
    for row in rows:
        seen.setdefault(flight_identity(row["flight_no"]), []).append(row)
    calls = Counter(r.get("callsign") for r in rows)
    previous = {}
    for old in yesterday:
        if old.get("capture_method") == "global" or old.get("route_evidence") == "padded_callsign":
            previous.setdefault(observation_call(old.get("callsign")), []).append(old)
    counts = Counter(p.get("callsign") for p in planes)
    transponders = Counter(p.get("hex") for p in planes)
    registrations = Counter(p.get("registration") for p in planes)
    eligible = []
    for ac in planes:
        if (counts[ac.get("callsign")] != 1 or transponders[ac.get("hex")] != 1
                or registrations[ac.get("registration")] != 1):
            continue
        try:
            row = candidate(ac, index, mainland, aircraft, now)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            continue
        if row:
            eligible.append(row)
    identities = Counter(r["flight_no"] for r in eligible)
    result = []
    for r in eligible:
        fn = r["flight_no"]
        if identities[fn] != 1:
            continue
        stats["matched"] += 1
        if fn in seen or r["callsign"] in calls:
            # The mainland pass can also see this aircraft, but without a
            # route. Keep that raw hit. Allow only its exact dated identity.
            if (r.get("route_evidence") != "padded_callsign" or not seen.get(fn)
                    or calls[r["callsign"]] != len(seen[fn])
                    or any(old.get("source") not in RADAR or old.get("origin") or old.get("destination")
                           or any(old.get(k) != r[k] for k in
                                  ("flight_date", "callsign", "registration", "icao_hex", "actual_aircraft"))
                           for old in seen[fn])):
                continue
        if any(continuing(r, old, index, now) for old in previous.get(observation_call(r["callsign"]), ())):
            stats["overnight"] += 1
            continue
        result.append(r)
        stats["regional"] += int(r["actual_aircraft"] in REGIONAL_TYPES)
    stats["added"] = len(result)
    return result, stats
