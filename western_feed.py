"""Bounded, public airline status lookups for western mainland routes.

A query or an itinerary is only a lead. Require both actual timestamps, a
specific leg, and independent aircraft evidence when the board omits a tail.
"""
from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import json
import re

import httpx
import western_watch

from backend.aviation_ref import (AIRCRAFT_TYPES, REGIONAL_TYPES, airframe_correction,
                                  flight_identity, flight_no_to_callsign)
from backend.flight_legs import PENDING, RADAR, observed
from backend import cz_context, movement_history as history

BJT = timezone(timedelta(hours=8))
# Priority for discovery only. Every result must independently identify both airports.
WEST = frozenset("""
URC KHG YIN HTN TWC KRL KRY YTW AAT KJI RQA AKU SHF ACF HMI TCG KCA IQM HQL FYN
NLT QSZ TLQ ZFL BPL DHH JBK LXA RKZ LZY NGQ BPX DDR LGZ APJ XNN YUS HXD GMQ HTT GOQ
LHW DNH IQN JIC LNL THQ YZY GXH JGN INC GYU ZHY XIY UYN ENY AKA HZG
CTU TFU KGT GZG DCY XIC JZH MIG PZI LZO NAO AHJ DZH GYS BZX YBP LZG
CKG CQW JIQ WXN WSK KMG DLU JHG LJG DIG LUM BSD TCZ LNJ JMJ WNH ZAT SYM CWJ NLH
KWE ZYI WMT TEN ACX AVA KJH BFJ LLB HZH LPF DEJ NNG KWL BHY LZH WUZ AEB HCJ YLX
HET BAV DSN HLD TGO NZH CIF HLH XIL UCB WUA YIE RLK NZL HUO ERL AXF EJN RHT
""".split())
PLATEAU = frozenset("LXA LZY NGQ BPX RKZ DDR LGZ APJ XNN YUS HXD GMQ HTT GOQ DCY KGT GZG AHJ JZH".split())
XINJIANG = frozenset("""
URC KHG YIN HTN TWC KRL KRY YTW AAT KJI RQA AKU SHF ACF HMI TCG KCA IQM HQL FYN
NLT QSZ TLQ ZFL BPL DHH JBK
""".split())

SC = "https://global.sichuanair.com"
CZ = "https://www.csair.com"
TV = "https://www.tibetairlines.com.cn"
# The first two boards support airport pairs. The Tibet board also supports
# a flight number, useful after the actual radar callsign has been observed.
PRIORITY = {
    "airline_3u": "CTULXA LXACTU CTULZY LZYCTU CKGLXA LXACKG XIYAKU AKUXIY TFULXA LXATFU "
                  "TFULZY LZYTFU CTUXNN XNNCTU TFUXNN XNNTFU XIYLXA LXAXIY TFUYIN YINTFU",
    "airline_cz": "URCKHG KHGURC URCHTN HTNURC URCYIN YINURC URCTWC TWCURC URCAKU AKUURC "
                  "URCKRL KRLURC URCKCA KCAURC URCAAT AATURC URCQSZ QSZURC URCTCG TCGURC",
    "airline_tv": "TV9874 TV9867 TV9882 TV9730 TV9844 TV6083 TV9884 TV9957",
}

# Only unambiguous full model names. smplAcfleet values such as 736 and
# 73P are cabin codes, not a manufacturer designation.
FULL_TYPES = {
    "B737-800": "B738", "B737-700": "B737", "B737-8": "B38M", "B737MAX8": "B38M",
    "A319-100": "A319", "A320-200": "A320", "A321-200": "A321",
    "A319NEO": "A19N", "A320NEO": "A20N", "A321NEO": "A21N",
    "A330-200": "A332", "A330-300": "A333", "A350-900": "A359",
    "B787-8": "B788", "B787-9": "B789", "B777-300ER": "B77W", "C919": "C919",
}
FAMILIES = {
    "A319": {"A319", "A19N"}, "A320": {"A320", "A20N"}, "A321": {"A321", "A21N"},
    "A330": {"A332", "A333", "A339"}, "A350": {"A359", "A35K"},
}


@dataclass(frozen=True)
class Leg:
    source: str
    number: str
    origin: str
    destination: str
    scheduled: datetime
    departed: datetime
    landed: datetime
    model: str = ""
    registration: str = ""
    # An additional field on the current operating carrier response only.
    # Never change a saved movement or infer a variant on replay from its family.
    layout: str = ""

    @property
    def day(self):
        return self.scheduled.date().isoformat()


def _stamp(raw):
    if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d(?::\d\d)?", raw):
        raise ValueError("Missing or invalid movement time")
    return datetime.fromisoformat(raw).replace(tzinfo=BJT)


def _leg(source, item):
    if source == "airline_3u":
        # The same result can contain both the through summary and its legs.
        if (item.get("airlineCode") != "3U" or item.get("flightStatus") != "到达"
                or str(item.get("stopCode")) != "0" or item.get("stopairport")
                or item.get("alternateFlightDetails")):
            return None
        tail = str(item.get("planeRegNo") or "").upper()
        if not re.fullmatch(r"(?:B-?)?[0-9][0-9A-Z]{3}", tail):
            return None
        return Leg(source, item["flightNo"], item["deptCityCode"], item["destCityCode"],
                   _stamp(item["deptFlightDate"] + " " + item["std"]),
                   _stamp(item["actualDeptDate"] + " " + item["atd"]),
                   _stamp(item["actualDestDate"] + " " + item["ata"]),
                   item["planeType"], "B-" + tail[-4:])
    if source == "airline_cz":
        if (item.get("fltSts") not in {"ONN", "ARR", "DLY"}
                or item.get("transArp") or "_" in str(item.get("soflSeqNr", ""))
                or item["fltNr"] != item["ocFltNr"]
                or item["actDepArp"] != item["depArp"] or item["actArvArp"] != item["arvArp"]):
            return None
        model = item.get("acfleet") or ""
        # Observed 32N responses label both A320neo and A321neo as A321NEO.
        # Never use that label (or the cabin code) as a model. An airborne
        # registration inside this exact segment can still identify the type.
        if item.get("smplAcfleet") == "32N" or model == "XXX":
            model = ""
        return Leg(source, item["fltNr"], item["depArp"], item["arvArp"],
                   _stamp(item["schDepDt"]), _stamp(item["actDepDt"]), _stamp(item["actArvDt"]),
                   model)
    if source == "airline_tv":
        # Do not depend on translated status strings. Both Actual fields
        # are mandatory and come from this specific FlightLegInfo entry.
        if ((item.get("OperatingAirline") or {}).get("Code") not in (None, "", "TV")
                or item.get("StopQuantity") not in (None, "", 0, "0") or item.get("StopAirport")
                or item.get("FlightStatus") in ("取消", "CNL", "CANCELLED", "DIVERTED", "备降")):
            return None
        dep, arr = item["DepartureDateTime"], item["ArrivalDateTime"]
        return Leg(source, item["FlightNumber"], item["DepartureAirport"]["LocationCode"],
                   item["ArrivalAirport"]["LocationCode"], _stamp(dep["Scheduled"]),
                   _stamp(dep["Actual"]), _stamp(arr["Actual"]),
                   (item.get("Equipment") or {}).get("AirEquipType") or "")
    return None


def parse(source, payload, query, day, airports, now):
    """Validate dates against the scheduled departure day, including overnight landings."""
    if not isinstance(payload, list):
        raise ValueError("Invalid flight list")
    if source == "airline_tv":
        payload = [item for group in payload if isinstance(group, dict)
                   for item in (group.get("FlightLegInfo") or [])]
    carrier = source.removeprefix("airline_").upper()
    legs = defaultdict(set)
    layouts = defaultdict(set)
    for item in payload:
        try:
            leg = _leg(source, item)
            if not leg or leg.day != day or not re.fullmatch(carrier + r"[0-9]{3,4}", leg.number):
                continue
            a, b = leg.origin, leg.destination
            if (not re.fullmatch("[A-Z]{6}", a+b) or a == b or a not in airports or b not in airports
                    or (query != leg.number and query != a+b)
                    or not isinstance(leg.model, str)
                    or not timedelta(minutes=10) <= leg.landed - leg.departed <= timedelta(hours=10)
                    or not -timedelta(hours=2) <= leg.departed - leg.scheduled < timedelta(days=1)
                    or leg.landed > now + timedelta(minutes=2)):
                continue
            legs[leg.number, a].add(leg)
            if source == "airline_cz" and leg.model == "A320":
                layouts[leg].add(str(item.get("smplAcfleet") or ""))
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    unique = (next(iter(group)) for group in legs.values() if len(group) == 1)
    return [replace(leg, layout="32C") if layouts.get(leg) == {"32C"} else leg
            for leg in unique]


def cz_connection(payload, query, legs, airports, now):
    """A CZ number lookup can return a completed connection scheduled after midnight.

    The through entry proves how the two operating legs are linked, never
    a third flight. Both legs must independently pass the ordinary parser.
    """
    if not re.fullmatch(r"CZ[0-9]{3,4}", query) or len(legs) != 1:
        return None
    first = legs[0]
    if first.number != query or first.source != "airline_cz":
        return None
    following = str(first.scheduled.date() + timedelta(days=1))
    if following > str(now.date()):
        return None
    rows = [row for row in payload if isinstance(row, dict) and row.get("fltNr") == query]
    if len(rows) != 3 or any(row.get("ocFltNr") != query or row.get("fltSts") not in ("ONN", "ARR")
                             for row in rows):
        return None
    other = parse("airline_cz", rows, query, following, airports, now)
    if len(other) != 1:
        return None
    onward = other[0]
    if (onward.origin != first.destination or onward.destination == first.origin
            or onward.scheduled.hour >= 4 or onward.landed > now or onward.departed.hour >= 6
            or onward.departed.date() != onward.scheduled.date()
            or not timedelta(minutes=10) <= onward.departed - first.landed <= timedelta(hours=6)):
        return None
    # Demand the exact ordered pair of carrier leg IDs as well as the route
    # and end clocks. A co-listed flight on the next date is not sufficient.
    by_id = {str(row.get("soflSeqNr")): row for row in rows}
    for ids, through in by_id.items():
        if not re.fullmatch(r"[0-9]+_[0-9]+", ids):
            continue
        left, right = ids.split("_")
        try:
            if (left != right and by_id[left]["depArp"] == first.origin
                    and by_id[right]["depArp"] == onward.origin
                    and through["depArp"] == through["actDepArp"] == first.origin
                    and through["transArp"] == onward.origin
                    and through["arvArp"] == through["actArvArp"] == onward.destination
                    and _stamp(through["schDepDt"]) == first.scheduled
                    and _stamp(through["actDepDt"]) == first.departed
                    and _stamp(through["actArvDt"]) == onward.landed):
                return onward
        except (ValueError, TypeError, KeyError):
            return None
    return None


def _note_cz_cancellations(watch, payload, pair, now):
    """Only an explicit same-day cancellation on a direct operating flight is displayable."""
    if not re.fullmatch('[A-Z]{6}', pair) or pair[:3] == pair[3:]:
        return
    a, b = pair[:3], pair[3:]
    revoked = set()
    candidates = {}
    for row in payload:
        if not isinstance(row, dict):
            continue
        fn = row.get("fltNr")
        if not isinstance(fn, str) or not re.fullmatch(r"CZ[0-9]{3,4}", fn):
            continue
        # A different status, a through service or a conflicting time for the
        # same number in this response rules out a cancellation notice.
        try:
            scheduled = _stamp(row.get("schDepDt"))
        except ValueError:
            revoked.add(fn)
            continue
        if (scheduled.date() != now.date() or row.get("fltSts") != "CNL"
                or fn != row.get("ocFltNr") or row.get("transArp") or "_" in str(row.get("soflSeqNr", ""))
                or (row.get("depArp"), row.get("arvArp")) != (a, b)
                or (row.get("actDepArp"), row.get("actArvArp")) != (a, b)
                or row.get("actDepDt") or row.get("actArvDt")
                or (fn in candidates and candidates[fn] != scheduled)):
            revoked.add(fn)
            continue
        candidates[fn] = scheduled
    if not candidates and "cancellations" not in watch:
        return
    if not isinstance(watch.get("cancellations"), dict):
        watch["cancellations"] = {}
    notices = watch["cancellations"]
    notices.pop(pair, None)
    numbers = sorted(candidates.keys() - revoked)
    if numbers:
        notices[pair] = [[fn, candidates[fn].isoformat(timespec="seconds"), now.isoformat(timespec="seconds")]
                         for fn in numbers]


def note_departures(watch, source, payload, pair, now):
    """Track current departures and return ETA hints from those same rows only."""
    day = now.date().isoformat()
    if watch.get("day") != day or source not in western_watch.PAIRS:
        return []
    if source == "airline_cz":
        _note_cz_cancellations(watch, payload, pair, now)
    active = {}
    estimates = {}
    rejected = set()
    if source == "airline_tv":
        payload = [r for group in payload if isinstance(group, dict)
                   for r in (group.get("FlightLegInfo") or []) if isinstance(r, dict)]
    for row in payload:
        if not isinstance(row, dict):
            continue
        try:
            if source == "airline_cz":
                fn, a, b = row["fltNr"], row["depArp"], row["arvArp"]
                if (fn != row["ocFltNr"] or row.get("transArp")
                        or "_" in str(row.get("soflSeqNr", ""))):
                    continue
                scheduled, off = row["schDepDt"], row.get("actDepDt")
                valid = (row.get("fltSts") == "AIR" and not row.get("actArvDt")
                         and row.get("actDepArp") == a and row.get("actArvArp") in (None, "", b))
            elif source == "airline_3u":
                fn, a, b = row["flightNo"], row["deptCityCode"], row["destCityCode"]
                if (row.get("airlineCode") != "3U" or str(row.get("stopCode")) != "0"
                        or row.get("stopairport") or row.get("alternateFlightDetails")):
                    continue
                scheduled = row["deptFlightDate"] + " " + row["std"]
                valid = (row.get("flightStatus") == "起飞" and not row.get("ata")
                         and not row.get("actualDestDate") and row.get("actualDeptDate") and row.get("atd"))
                off = row["actualDeptDate"] + " " + row["atd"] if valid else None
            else:
                fn = row["FlightNumber"]
                a, b = row["DepartureAirport"]["LocationCode"], row["ArrivalAirport"]["LocationCode"]
                if ((row.get("OperatingAirline") or {}).get("Code") not in (None, "", "TV")
                        or row.get("StopQuantity") not in (None, "", 0, "0") or row.get("StopAirport")):
                    continue
                scheduled = row["DepartureDateTime"]["Scheduled"]
                off = row["DepartureDateTime"].get("Actual")
                valid = (not row["ArrivalDateTime"].get("Actual")
                         and row.get("FlightStatus") not in ("取消", "CNL", "CANCELLED", "备降", "DIVERTED", "到达", "ARR"))
            if (a + b != pair or a == b or not re.fullmatch(source[-2:].upper() + r"\d{3,4}", fn)
                    or scheduled[:10] != day):
                continue
            if not valid or not off:
                rejected.add(fn)
                continue
            at = _stamp(off)
            if (at.date() != now.date() or not at <= now < at + timedelta(hours=6)
                    or not -timedelta(hours=2) <= at - _stamp(scheduled) < timedelta(days=1)
                    or (fn in active and active[fn] != at)):
                rejected.add(fn)
                continue
            active[fn] = at
            if source == "airline_cz":
                eta = row.get("latestArvDt")
            elif source == "airline_tv":
                eta = row["ArrivalDateTime"].get("Estimated")
            else:
                continue
            # An invalid or disputed estimate must not erase an observed departure.
            if fn in estimates and estimates[fn] != eta:
                estimates[fn] = None
            else:
                estimates[fn] = eta
        except (AttributeError, TypeError, KeyError, ValueError, OverflowError):
            continue
    if not isinstance(watch.get("departures"), dict):
        watch["departures"] = {}
    by_pair = watch["departures"]
    by_pair.pop(pair, None)  # a successful refresh supersedes only this direction
    numbers = sorted(active.keys() - rejected)
    if numbers:
        by_pair[pair] = [[fn, active[fn].isoformat(timespec="seconds"), now.isoformat(timespec="seconds")]
                         for fn in numbers]
    hints = []
    for fn in numbers:
        eta = estimates.get(fn)
        if eta:
            try:
                if active[fn] < _stamp(eta) <= active[fn] + timedelta(hours=6):
                    hints.append(eta)
            except ValueError:
                continue
    return hints


def fleet_codes(payload, legs):
    """Preserve CZ layout codes only on the exact accepted, landed segments."""
    accepted = set(legs)
    codes = set()
    for item in payload:
        try:
            code = item.get("smplAcfleet")
            if code in cz_context.CODES:
                leg = _leg("airline_cz", item)
                if leg and leg in accepted:
                    codes.add((*receipt(leg)[:6], code))
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    return sorted(codes)


def radar_index(rows):
    """Preserve independent observations, including ones superseded by a correction."""
    result = defaultdict(list)
    for row in rows:
        for item in (row, *row.get("prior_observations", [])):
            if item.get("source") not in RADAR | {"adsb_trace", "radar_segment"} or not item.get("registration"):
                continue
            try:
                when = datetime.fromisoformat(item["captured_at"])
                if when.tzinfo:
                    result[flight_identity(item["flight_no"])].append((when, item))
            except (KeyError, ValueError, TypeError):
                continue
            for sample in item.get("radar_times") or []:
                try:
                    epoch, source = sample
                    if not isinstance(epoch, int) or source not in RADAR:
                        continue
                    seen = datetime.fromtimestamp(epoch, BJT)
                    if seen.date().isoformat() == item.get("flight_date"):
                        fix = dict(item, source=source, captured_at=seen.isoformat(timespec="seconds"))
                        result[flight_identity(item["flight_no"])].append((seen, fix))
                except (KeyError, ValueError, TypeError, OSError, OverflowError):
                    continue
    return result


def _in_air(leg, sightings, tails):
    matches = {}
    for at, row in sightings.get(flight_identity(leg.number), ()):
        if (row.get("callsign") != flight_no_to_callsign(leg.number)
                or not leg.departed + timedelta(minutes=2) <= at <= leg.landed - timedelta(minutes=2)):
            continue
        tail = row["registration"]
        hit = tails.get(tail)
        if not hit or (row.get("icao_hex") and row["icao_hex"].upper() != hit[1]):
            return None
        reported = row.get("actual_aircraft")
        correction = airframe_correction(tail, row.get("icao_hex"), reported)
        indexed = airframe_correction(tail, hit[1], hit[0])
        if (correction[0] if correction else reported) not in (None, "", "UNKNOWN", (indexed or hit)[0]):
            return None
        matches[tail] = row
    return next(iter(matches.values())) if len(matches) == 1 else None


def identify(leg, sightings, tails, now):
    """Do not propagate the aircraft across a stop, even on the same flight number."""
    extra = {}
    tail = leg.registration
    sighting = None
    if not tail:
        sighting = _in_air(leg, sightings, tails)
        if sighting:
            tail = sighting["registration"]
            extra.update(registration_source=sighting["source"], radar_captured_at=sighting["captured_at"])
    label = leg.model.upper().strip().replace(" ", "")
    full = FULL_TYPES.get(label)
    # The public CZ board used A320NEO on CZ6249/6250 operated by
    # B-8339 and B-8847 (both A320-214). Preserve the board label but
    # require independent in-flight evidence for the actual variant.
    ambiguous_a320 = leg.source == "airline_cz" and label == "A320NEO"
    if ambiguous_a320 and not sighting:
        return None
    if tail:
        if not tails.get(tail):
            return None
        model, hx = tails[tail]
        correction = airframe_correction(tail, hx, model)
        if correction:
            model, extra["model_url"] = correction
        if ambiguous_a320:
            if (model not in FAMILIES["A320"] or not hx
                    or (sighting.get("icao_hex") or "").upper() != hx
                    or sighting.get("actual_aircraft") != model):
                return None
            extra["reported_aircraft"] = label
        elif label and model not in FAMILIES.get(label, {full or label}):
            return None
        extra["model_source"] = "airframe_reference" if correction else "tar1090"
    elif full:
        model, hx = full, ""
        extra["model_source"] = leg.source
    elif (leg.source == "airline_cz" and leg.model == "A320" and leg.layout == "32C"
          and leg.landed <= now):
        # CZ publishes 32C as its 168-seat A320. Require the completed leg's
        # explicit A320 as well. Never rescue a rejected in-flight identity
        # with the layout, or apply this to 32N, a generic A320 or other airlines.
        if any(leg.departed <= at <= leg.landed for at, _ in sightings.get(leg.number, ())):
            return None
        model, hx = "A320", ""
        extra.update(model_source=leg.source, reported_aircraft=leg.model,
                     airline_layout=leg.layout,
                     model_url="https://www.csair.com/sg/zh/tourguide/flight_service/"
                               "cabin_layout/kongke/1cn6glc00sard.shtml")
    else:
        return None
    if model not in AIRCRAFT_TYPES:
        return None
    return observed(leg.number, leg.day, leg.origin, leg.destination, model, leg.source,
                    now, tail, hx, status="landed", dep_time_sched=leg.scheduled.strftime("%H:%M"),
                    dep_time_actual=leg.departed.strftime("%H:%M"), arr_time_actual=leg.landed.strftime("%H:%M"),
                    dep_date_actual=leg.departed.date().isoformat(), arr_date_actual=leg.landed.date().isoformat(),
                    **extra)


async def _json(client, method, url, **kwargs):
    # These are public, read-only status forms. Don't forward cookies or
    # form state on a redirect, and never persist the response envelope.
    response = await client.request(method, url, follow_redirects=False, **kwargs)
    response.raise_for_status()
    if len(response.content) > 1_000_000:
        raise ValueError("Unexpected airline response")
    data = json.loads(response.content)
    if not isinstance(data, dict):
        raise ValueError("Missing airline status")
    return data


async def _tibet(client, query, day):
    # Only the fixed public passenger query. Never follow an action from a response.
    url = TV + "/common/ajaxCommon"
    headers = {"Referer": TV + "/stdair/homepage", "Origin": TV}
    action = "/common/processFlightStatusQuery.do"
    async def submit(data):
        return await _json(client, "POST", url, headers=headers,
                           json={"url": "http://@@domain@@/ibe" + action, "data": data})

    page = await client.get(headers["Referer"], follow_redirects=False)
    page.raise_for_status()
    if 'id="flightNo"' not in page.text or 'id="flightDate"' not in page.text:
        raise ValueError("Missing flight search form")
    initial = await submit({})
    form = initial["FlightStatus"]["processFlightStatusQuery"]["processFlightStatusQueryForm"]
    if form["action"] != action:
        raise ValueError("Unexpected airline form")
    if query.isalpha():
        if 'id="DepartureHBDT"' not in page.text or 'id="ArrivalHBDT"' not in page.text:
            raise ValueError("Missing airport pair search form")
        form["DepartureAirport"]["value"] = query[:3]
        form["ArrivalAirport"]["value"] = query[3:]
        form["Type"]["value"] = "byCityPair"
    else:
        form["FlightNumber"]["value"] = query
        form["Type"]["value"] = "byFlightNumber"
    form["DepartureDate"]["value"] = day
    result = await submit(form)
    return _tibet_results(result)


def _tibet_results(result):
    # The public flight form also uses Error for a valid empty search.
    # Never suppress an outage, a changed form or an unrelated -2 response.
    if "FlightStatusResult" in result:
        return result["FlightStatusResult"]["FlightInfoDetails"]
    error = result.get("FlightStatus", {}).get("Error", {})
    if (str(error.get("Code")) == "-2" and
            error.get("ShortText") == "Did not find the corresponding flight information"):
        return []
    raise ValueError("Unrecognized Tibet Airlines flight status")


async def request_status(client, source, query, day):
    if source == "airline_tv":
        if not (re.fullmatch("TV[0-9]{3,4}", query) or (
                re.fullmatch("[A-Z]{6}", query) and query[:3] != query[3:])):
            raise ValueError("Invalid flight")
        return await _tibet(client, query, day)
    by_number = re.fullmatch(source[-2:].upper() + r"\d{3,4}", query)
    if not by_number and not re.fullmatch("[A-Z]{6}", query):
        raise ValueError("Invalid flight or airport pair")
    if source == "airline_3u":
        endpoint = "by-flight-no" if by_number else "by-route"
        fields = {"flightNo": query} if by_number else {"deptCityCode": query[:3], "destCityCode": query[3:]}
        obj = await _json(client, "POST", SC + "/api/flight-status/" + endpoint,
                          headers={"Origin": SC, "Referer": SC + "/online-services/flight-status"},
                          json={**fields, "deptFlightDate": day})
        return obj["result"] if obj.get("success") is True else _empty(obj)
    if source == "airline_cz":
        fields = {"fltNr": query[2:].zfill(4)} if by_number else {"dep": query[:3], "arr": query[3:]}
        obj = await _json(client, "GET", CZ + "/portal/flight/flightDynamic",
                          headers={"Referer": CZ + "/cn/status/"},
                          params={**fields, "date": day.replace("-", ""), "lang": "zh-cn"})
        if obj.get("success") is False and str(obj.get("errorCode")) == "60402":
            return []  # China Southern's explicit no-flight result, not an outage.
        return obj["data"] if obj.get("success") is True else _empty(obj)
    raise ValueError("Invalid board")


def _empty(obj):
    if obj.get("errorCode") == "FS008":
        return []
    raise ValueError("Airline lookup unavailable")


def pair_pool(source, index, airports, today):
    prefix = "CSC" if source == "airline_3u" else "CSN"
    region = XINJIANG if source == "airline_cz" else PLATEAU
    counts = Counter()
    for cs, path in index.routes.items():
        if not cs.startswith(prefix) or not cs[3:].isdigit():
            continue
        for a, b in zip(path, path[1:]):
            if (a != b and {a, b} <= WEST and {a, b} <= airports
                    and (source != "airline_cz" or {a, b} & XINJIANG)):
                counts[a+b] += 1
    core = [p for p in PRIORITY[source].split() if {p[:3], p[3:]} <= airports]
    rest = sorted(counts.keys() - set(core), key=lambda p: (-counts[p], p))
    high = [p for p in rest if {p[:3], p[3:]} & region]
    low = [p for p in rest if p not in high]
    # Rotate the longer tail on days where GitHub scheduled fewer sweeps.
    for group in high, low:
        offset = today.toordinal() * 37 % max(1, len(group))
        core.extend(group[offset:] + group[:offset])
    return core


def _active_pairs(source, pairs, directory, day, airports):
    """Promote proven western sectors. Keep room for previously unseen routes."""
    if source not in ("airline_3u", "airline_cz"):
        return pairs
    carrier = source[-2:].upper()
    core = set(PRIORITY[source].split())
    # The target day and later results must never leak into the ranking.
    days = defaultdict(set)
    frequencies = Counter()
    for gap in range(1, 8):
        prior = str(day - timedelta(days=gap))
        try:
            _, arrivals = history.read_day(directory.parent / "movements", prior)
        except (ValueError, OSError):
            continue
        for fn, a, b, *_ in history.unambiguous(arrivals):
            if (fn[:2] != carrier or {a, b} - WEST or {a, b} - airports
                    or a + b in core or (carrier == "CZ" and not {a, b} & XINJIANG)):
                continue
            days[a+b].add(gap)
            frequencies[a+b] += 1
    region = XINJIANG if carrier == "CZ" else PLATEAU
    ranked = sorted((q for q, seen in days.items() if len(seen) >= 2 or 7 in seen),
                    key=lambda q: (-len(days[q]), 7 not in days[q],
                                   not {q[:3], q[3:]} & region, -frequencies[q], min(days[q]), q))
    # One matching weekday is a lead for less frequent regional services.
    # Retain at least one rotating slot for each promoted search.
    limit = 36 if carrier == "3U" else 10
    priority = ranked[:limit]
    if not priority:
        return pairs
    promote = set(priority)
    spare = iter(q for q in pairs if q not in core and q not in promote)
    active = [q for q in pairs if q in core]
    for q in priority:
        active.append(q)
        other = next(spare, None)
        if other:
            active.append(other)
    return active + list(spare)

def tv_numbers(rows, index):
    # The public Tibet feed normally lacks a tail or type. Start with
    # time-stamped radar hits, including pending multi-stop sightings.
    result = set()
    for row in rows:
        n = row.get("flight_no", "")
        if (not re.fullmatch(r"TV\d{3,4}", n) or row.get("source") not in RADAR
                or not row.get("registration") or not row.get("captured_at")):
            continue
        path = index.routes.get(row.get("callsign")) or (row.get("origin"), row.get("destination"))
        if PLATEAU.intersection(path) or len(WEST.intersection(path)) >= 2:
            result.add(n)
    return sorted(result)


def unresolved_numbers(source, rows, index):
    """Prioritize regional aircraft and interior stops, including unknown routes."""
    carrier = source[-2:].upper()
    scores = {}
    for row in rows:
        fn = row.get("flight_no", "")
        if (not re.fullmatch(carrier + r"\d{3,4}", fn) or row.get("source") not in RADAR
                or (row.get("status") != PENDING and row.get("origin") and row.get("destination"))):
            continue
        route = index.routes.get(row.get("callsign")) or (row.get("origin"), row.get("destination"))
        area = PLATEAU if carrier == "3U" else XINJIANG
        score = (row.get("actual_aircraft") not in REGIONAL_TYPES, not area.intersection(route),
                 not WEST.intersection(route), row.get("status") != PENDING)
        scores[fn] = min(score, scores.get(fn, score))
    return sorted(scores, key=lambda fn: (*scores[fn], fn))


def stopover_scores(rows, day, index, airports, carriers, arrivals=()):
    """Rank dated leads only. A callsign never assigns a tail to another segment."""
    rows = [r for r in rows if r.get("flight_date") == day and (r.get("flight_no") or "")[:2] in carriers]
    known = {(flight_identity(r["flight_no"]), r.get("origin"), r.get("destination")) for r in rows
             if r.get("status") != PENDING and r.get("source") != "demo"
             and r.get("actual_aircraft") not in (None, "", "UNKNOWN")}
    # Saved movements already get an independent aircraft matching pass.
    # Don't spend more airline queries on the same proven sector.
    known.update(item[:3] for item in arrivals)
    scores = {}
    for number, fixes in radar_index(rows).items():
        if number[:2] not in carriers or not re.fullmatch(r"[A-Z0-9]{2}\d{3,4}", number):
            continue
        cs = flight_no_to_callsign(number)
        path = index.itinerary(cs)
        if not path or not 3 <= len(path) <= 4 or len(set(path)) != len(path):
            continue
        # An international continuation need not disqualify a domestic sector.
        missing = [(a, b) for a, b in zip(path, path[1:])
                   if {a, b} <= airports and (number, a, b) not in known]
        if not missing:
            continue
        timed = [item for at, item in fixes if item.get("callsign") == cs and item.get("flight_date") == day
                 and at.astimezone(BJT).date().isoformat() == day]
        if not timed:
            continue
        west = any({a, b} <= WEST for a, b in missing)
        remote = any(PLATEAU.intersection(pair) or XINJIANG.intersection(pair) for pair in missing)
        regional = any(item.get("actual_aircraft") in REGIONAL_TYPES for item in timed)
        if not west and (number.startswith("TV") or not (number.startswith("3U") or remote or regional)):
            continue
        scores[number] = (not west, not remote, not regional, -len(missing), number)
    return scores


def overnight_jobs(today, directory, index, airports, hna_carriers):
    """One shared scan of older flight dates. Only schedule missing timed stopovers."""
    limits = {"airline_3u": 24, "airline_tv": 12, "airline_hna": 12}
    carriers = {"3U", "TV"} | set(hna_carriers)
    candidates = defaultdict(list)
    if directory and airports:
        for age in (10, 9, 8):
            day = str(today - timedelta(days=age))
            path = directory / (day + ".json")
            if not path.is_file():
                continue
            try:
                rows = json.loads(path.read_bytes())
                _, arrivals = history.read_day(directory.parent / "movements", day)
                scores = stopover_scores(rows, day, index, airports, carriers, arrivals)
            except (OSError, ValueError, AttributeError, TypeError, KeyError):
                continue
            # A completed HNA search already returned all available segments.
            seen = {flight_identity(r["flight_no"]) for r in rows if r.get("source") == "airline_hna"}
            for fn, score in scores.items():
                source = "airline_hna" if fn[:2] in hna_carriers else "airline_" + fn[:2].lower()
                if fn in seen:
                    continue
                candidates[source].append((score[:3], -age, score[3:], fn))
    return {name: [[fn, -age] for _, age, _, fn in sorted(candidates[name])[:limit]]
            for name, limit in limits.items()}


def historical_gaps(source, days, directory, index, airports):
    """Revisit timed stopovers before expiry, western sectors first."""
    carrier = source[-2:].upper()
    leads = []
    for age, day in days.items():
        if age < (4 if carrier == "TV" else 2):
            continue
        rows = json.loads((directory / (day + ".json")).read_bytes())
        try:
            _, arrivals = history.read_day(directory.parent / "movements", day)
        except (ValueError, OSError):
            arrivals = ()
        scores = stopover_scores(rows, day, index, airports, {carrier}, arrivals)
        # Round robin across dates within each tier, starting with the oldest.
        for rank, number in enumerate(sorted(scores, key=scores.get)):
            leads.append((scores[number][0], rank, -age, number))
    return [[number, -negative_age] for _, _, negative_age, number in sorted(leads)]


def _open_numbers(source, directory, day, rows, index):
    return _unconfirmed(unresolved_numbers(source, rows, index), directory, day, index)


def _unconfirmed(numbers, directory, day, index):
    """Skip a by-number repeat only when every leg has its own actual arrival."""
    try:
        _, arrivals = history.read_day(directory.parent / "movements", day)
    except (OSError, ValueError):
        return numbers
    confirmed = {item[:3] for item in history.unambiguous(arrivals)}
    remaining = []
    for fn in numbers:
        route = index.itinerary(flight_no_to_callsign(fn))
        if (not route or len(route) < 2 or len(set(route)) != len(route)
                or any((fn, a, b) not in confirmed for a, b in zip(route, route[1:]))):
            remaining.append(fn)
    return remaining


def _outside_arrival(source, day, rows, saved, airports):
    """Find by-number leads when the route index misses an entire stopover.

    The fix may be on either side of the confirmed western segment. Only
    another dated airline reply can establish its route and actual times.
    """
    carrier = source[-2:].upper()
    region = XINJIANG if carrier == "CZ" else PLATEAU
    grouped = defaultdict(set)
    for item in saved:
        if item[0].startswith(carrier):
            grouped[item[0]].add(item[:6])
    windows = {}
    for fn, group in grouped.items():
        if len(group) != 1:
            continue  # multiple segments or contradictory clocks
        _, a, b, _, dep, arr = next(iter(group))
        if {a, b} <= WEST and {a, b} <= airports and region.intersection((a, b)):
            windows[fn] = datetime.fromisoformat(dep), datetime.fromisoformat(arr)
    candidates = {}
    subset = [r for r in rows if r.get("flight_no") in windows and r.get("flight_date") == day]
    for fn, fixes in radar_index(subset).items():
        if fn not in windows:
            continue
        dep, arr = windows[fn]
        for at, row in fixes:
            if (row.get("source") not in RADAR or row.get("callsign") != flight_no_to_callsign(fn)
                    or at.astimezone(BJT).date().isoformat() != day
                    or not re.fullmatch(r"B-[0-9][0-9A-Z]{3}", row.get("registration") or "")
                    or not re.fullmatch(r"[A-F0-9]{6}", row.get("icao_hex") or "")):
                continue
            # Never use an overnight observation or a small clock difference
            # as evidence of a second domestic leg.
            gap = max(dep - at, at - arr)
            if not timedelta(minutes=25) <= gap <= timedelta(hours=9):
                continue
            pair = {row.get("origin"), row.get("destination")} - {None, ""}
            if not pair <= airports:
                continue
            # Review a potentially wrong published route before a blank one.
            rank = int(row.get("status") == PENDING or len(pair) != 2)
            candidates[fn] = min(rank, candidates.get(fn, rank))
    return candidates


def stopover_airports(receipts, day):
    """Airports of exactly two consecutive, same-day legs including a western pair."""
    if len(receipts) != 2:
        return set()
    first, second = sorted(receipts, key=lambda r: r[4])
    airports = {first[1], first[2], second[2]}
    if (first[0] != second[0] or first[2] != second[1] or len(airports) != 3
            or not any({r[1], r[2]} <= WEST for r in receipts)
            or any(r[4][:10] != day or r[5][:10] != day for r in receipts)
            or not timedelta(minutes=15) <= (datetime.fromisoformat(second[4])
                                              - datetime.fromisoformat(first[5])) <= timedelta(hours=4)):
        return set()
    return airports


def _partial_sectors(source, today, directory, airports, checked):
    """Find single legs of a previously documented two-leg western service.

    Older and newer receipts may both flag an incomplete day. We request
    the operating number again, never fill any field from another date.
    """
    prefix = source[-2:].upper()
    examples = defaultdict(lambda: defaultdict(set))
    singles = []
    complete = set()
    # Two weeks of compact receipts as hints, only seven days of lookups.
    for age in range(1, 15):
        day = str(today - timedelta(days=age))
        try:
            _, saved = history.read_day(directory.parent / "movements", day)
        except (OSError, ValueError):
            continue
        routes = defaultdict(set)
        for row in saved:
            if row[0].startswith(prefix):
                routes[row[0]].add(row[:6])
        for fn, legs in routes.items():
            if any(not set(r[1:3]) <= WEST or not set(r[1:3]) <= airports for r in legs):
                continue
            if stopover_airports(legs, day):
                route = tuple(r[1:3] for r in sorted(legs, key=lambda r: r[4]))
                complete.add((fn, age))
                for pair in route:
                    examples[fn, pair][route].add(age)
            elif (len(legs) == 1 and age <= 7 and fn not in checked.get(day, ())
                  and (directory / (day + ".json")).is_file()):
                row, = legs
                if row[4][:10] == row[5][:10] == day:
                    singles.append((fn, age, row[1:3]))

    leads = []
    for fn, age, pair in singles:
        matches = examples.get((fn, pair))
        if matches and len(matches) == 1:
            days, = matches.values()
            leads.append((age != 1, -len(days), -age, fn))
    return [[fn, -neg_age] for _, _, neg_age, fn in sorted(leads)], complete


def review_partial_sectors(source, state, today, directory, airports):
    """Spend only unused history slots after the overnight and recurring checks."""
    watch = state["today_watch"]
    if "partial_review" in watch or state["cursor"] or state.get("attempts"):
        return  # plan once, never rewrite a queue in progress
    gap = watch.get("gap_review", {})
    if source != "airline_3u" and gap.get("day") != str(today - timedelta(days=1)):
        return
    jobs = state["jobs"]
    capacity = western_watch.capacity(source)
    used = len(gap.get("selected", ()))
    fixed = 10 + len(watch.get("follow", ())) + used
    room = capacity - watch["used"] - len(watch["pending"]) - fixed
    # Keep the original eight discovery turns and eight retries. Live
    # arrivals still preempt all historical work in collect().
    budget = min(4 if source == "airline_3u" else 2, 16 - used,
                 room - 8 - western_watch.DELAY_RETRIES)
    if budget <= 0:
        return
    checked = state.get("number_checks", {})
    leads, complete = _partial_sectors(source, today, directory, airports, checked)
    core = set(PRIORITY[source].split()) | {p.split("/")[0] for p in western_watch.PAIRS[source].split()}
    core.update(fn for fn, _, _ in history.WATCH)
    night = state.get("overnight", {})
    head = jobs[:fixed]
    done = head
    if night.get("day") == str(today):
        done = done + night.get("jobs", [])[:night.get("cursor", 0)]
    rest = jobs[fixed:]
    selected = []
    for job in leads:
        if len(selected) >= budget:
            break
        if job in done:
            continue
        if job in rest:
            rest.remove(job)
        elif len(head) + len(selected) + len(rest) >= capacity:
            # Only reuse an already complete number or an ordinary
            # rotating discovery pair. Preserve every timed/priority lead.
            spare = next((i for i in reversed(range(len(rest)))
                          if rest[i][1] == 1 and rest[i][0] not in core
                          and (tuple(rest[i]) in complete or rest[i][0].isalpha())), None)
            if spare is None:
                continue
            rest.pop(spare)
        selected.append(job)
    if selected:
        state["jobs"] = head + selected + rest
    watch["partial_review"] = dict(selected=selected, checked=[])


def _disjoint_leads(source, day, rows, saved, directory, airports, eligible):
    """Only move an existing job. A previous itinerary cannot identify yesterday's flight."""
    numbers = {fn for fn, age in eligible if age == 1 and fn.startswith(source[-2:].upper())}
    numbers.difference_update(r[0] for r in saved)
    signals = defaultdict(list)
    for row in rows:
        if row.get("flight_no") in numbers and row.get("flight_date") == day:
            signals[row["flight_no"]].append(row)
    pending = {}
    for fn, items in signals.items():
        if len(items) != 1:
            continue
        row = items[0]
        pair = {row.get("origin"), row.get("destination")}
        if (len(pair) != 2 or not pair <= airports or row.get("source") not in RADAR
                or row.get("status") not in (None, "", "observed") or row.get("capture_method")
                or row.get("prior_observations") or row.get("callsign") != flight_no_to_callsign(fn)
                or not re.fullmatch(r"B-[0-9][0-9A-Z]{3}", row.get("registration") or "")
                or not re.fullmatch(r"[A-F0-9]{6}", row.get("icao_hex") or "")):
            continue
        if any(str(at.astimezone(BJT).date()) == day for at, _ in radar_index(items).get(fn, ())):
            pending[fn] = pair
    suggested = set()
    for offset in range(1, 8):
        if not pending:
            break
        prior = str(datetime.fromisoformat(day).date() - timedelta(days=offset))
        try:
            _, entries = history.read_day(directory.parent / "movements", prior)
        except (OSError, ValueError):
            break
        by_number = defaultdict(set)
        for item in entries:
            if item[0] in pending:
                by_number[item[0]].add(item[:6])
        # Use only the last day with a receipt. A conflicting or partial
        # itinerary cannot be bypassed in favour of an older route.
        for fn, receipts in by_number.items():
            pair = pending.pop(fn)
            route = stopover_airports(receipts, prior)
            if route and route <= airports and pair.isdisjoint(route):
                suggested.add(fn)
    return suggested


def prioritize_stopovers(source, state, now, directory, airports):
    """Reorder spare history slots once after the morning's overnight reviews."""
    watch = state["today_watch"]
    if (source not in ("airline_cz", "airline_tv") or "stopover_review" in watch
            or not 8 <= now.hour < 16 or watch.get("day") != str(now.date())):
        return
    jobs = state["jobs"]
    review = watch.get("gap_review", {})
    remaining = set(review.get("selected", ())) - set(review.get("checked", ()))
    if remaining:
        return
    # Do not interrupt an in-flight retry, the fixed first ten searches,
    # overnight follow-ups, or the first four ordinary rotating lookups.
    partial = watch.get("partial_review", {}).get("selected", ())
    fixed = max(state["cursor"] + int(bool(state.get("attempts"))),
                10 + len(watch.get("follow", ())) + len(review.get("selected", ())) + len(partial) + 4)
    room = western_watch.history_room(watch, now) - (fixed - state["cursor"])
    budget = min(6, room // 2, len(jobs) - fixed)
    if budget <= 0:
        return
    eligible = {tuple(job) for job in jobs[fixed:]} - {tuple(job) for job in jobs[:fixed]}
    ranked = []
    for age in (1, 2):
        day = str(now.date() - timedelta(days=age))
        path = directory / (day + ".json")
        if not path.is_file():
            continue
        try:
            _, saved = history.read_day(directory.parent / "movements", day)
            rows = json.loads(path.read_bytes())
            leads = _outside_arrival(source, day, rows, saved, airports)
            if age == 1:
                for fn in _disjoint_leads(source, day, rows, saved, directory, airports, eligible):
                    leads[fn] = -1
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            continue
        # Rotate equal-priority leads. A busy airport must not always
        # displace the same high flight numbers. Reserve the last two
        # places for older sightings when yesterday is oversubscribed.
        for rank in (-1, 0, 1):
            group = sorted(fn for fn, r in leads.items() if r == rank and (fn, age) in eligible)
            offset = now.date().toordinal() % max(1, len(group))
            for i, fn in enumerate(group[offset:] + group[:offset]):
                if rank == -1 and i >= 2:
                    break  # Keep most slots for leads backed by same-day receipts.
                tier = 2 if age == 1 and i >= max(1, budget - 2) else age - 1
                ranked.append((rank, tier, i, fn, age))
    selected = [[fn, age] for _, _, _, fn, age in sorted(ranked)[:budget]]
    if selected:
        rest = jobs[fixed:]
        for job in selected:
            rest.remove(job)
        for i, job in enumerate(selected):
            rest.insert(2 * i, job)
        state["jobs"] = jobs[:fixed] + rest
    watch["stopover_review"] = dict(selected=selected, checked=[])


def tibet_pairs(day, index, airports):
    """Query both directions on busy routes, plus rotating high-altitude sectors."""
    fixed = [q for q in ("CTULXA", "LXACTU", "CTULZY", "LZYCTU", "XNNYUS", "YUSXNN")
             if {q[:3], q[3:]} <= airports]
    routes = set()
    for cs, path in index.routes.items():
        if not re.fullmatch(r"TBA\d{3,4}", cs) or not path:
            continue
        for a, b in zip(path, path[1:]):
            if (a != b and {a, b} <= airports and {a, b} <= WEST
                    and PLATEAU.intersection((a, b)) and a+b not in fixed):
                routes.add(a+b)
    choices = sorted(routes)
    start = day.toordinal() * 4 % max(1, len(choices))
    return fixed + (choices[start:] + choices[:start])[:4]


def tibet_discovery(day, directory, airports, already):
    """Seed missing flight numbers only. A lead never supplies a route or aircraft."""
    hints = []
    # Winter 2026/27, published by the Tibet Department of Culture and Tourism.
    # LXA–BPX–KMG daily and LXA–LJG–TCZ Tue/Thu/Sat. Dates are local departure dates.
    # https://wlt.xizang.gov.cn/xccx/lytg/202610/t20261009_561887.html
    # https://wlt.xizang.gov.cn/xccx/lytg/202610/t20261012_562262.html
    if "2026-10-25" <= day.isoformat() <= "2027-03-27":
        if {"LXA", "BPX", "KMG"} <= airports:
            hints.extend(("TV9883", "TV9884"))
        if day.isoweekday() in (2, 4, 6) and {"LXA", "LJG", "TCZ"} <= airports:
            hints.extend(("TV9709", "TV9710"))

    # A service can vanish from both live radar and the route index. Revisit
    # same-weekday movements and frequent western flight numbers independently.
    seen = defaultdict(set)
    for age in (*range(1, 8), 14, 21):
        try:
            _, arrivals = history.read_day(directory.parent / "movements", str(day - timedelta(days=age)))
        except (ValueError, OSError):
            continue
        for fn, a, b, *_ in history.unambiguous(arrivals):
            if (fn.startswith("TV") and {a, b} <= airports
                    and (PLATEAU.intersection((a, b)) or {a, b} <= WEST)):
                seen[fn].add(age)
    recurring = sorted(fn for fn, ages in seen.items() if fn not in already and fn not in hints
                       and (7 in ages or len(ages & {14, 21}) == 2 or sum(k < 7 for k in ages) >= 2))
    start = day.toordinal() % max(1, len(recurring))
    hints.extend(recurring[start:] + recurring[:start])
    # Part of the existing 29 discovery slots. Leave at least 17 for rotation.
    return [fn for fn in hints if fn not in already][:12]


def plan(source, today, directory, index, airports):
    """Reconstruct the small daily query queue only once. No extra scheduler."""
    days = {age: (today - timedelta(days=age)).isoformat() for age in range(1, 8)}
    days = {age: d for age, d in days.items() if (directory / (d + ".json")).is_file()}
    if source == "airline_tv":
        jobs = []
        # Include radar-dark routes. A board-only movement stays out of
        # analytics until an independent aircraft match is available.
        extra = sorted("TV" + cs[3:] for cs, path in index.routes.items()
                       if re.fullmatch(r"TBA\d{3,4}", cs) and PLATEAU.intersection(path)
                       and set(path) <= airports)
        # Advance by the minimum rotating share, so no gap appears when
        # recurring services occupy their full share on successive days.
        offset = today.toordinal() * 17 % max(1, len(extra))
        priority = PRIORITY[source].split()
        for age in (1, 2, 3):
            if age not in days:
                continue
            rows = json.loads((directory / (days[age] + ".json")).read_bytes())
            numbers = tv_numbers(rows, index)
            if age == 1:
                known = set(priority) | set(numbers)
                leads = tibet_discovery(today - timedelta(days=1), directory, airports, known)
                unseen = [n for n in extra[offset:] + extra[:offset] if n not in known and n not in leads]
                pairs = tibet_pairs(today - timedelta(days=1), index, airports)
                numbers = list(dict.fromkeys([*priority, *pairs, *leads, *numbers, *unseen[:29 - len(leads)]]))
            else:
                # Free budget for airport discovery only after all named legs
                # of an older aircraft observation have their own receipts.
                numbers = _unconfirmed(numbers, directory, days[age], index)
            jobs.extend([n, age] for n in numbers)
        if len(jobs) < 144:
            jobs.extend(historical_gaps(source, days, directory, index, airports))
        if 1 in days and len(jobs) < 144:
            # On quiet days, give western routes with no recent radar hits
            # a rotating share of the unused lookups (including non-plateau stops).
            spare = sorted("TV" + cs[3:] for cs, path in index.routes.items()
                           if re.fullmatch(r"TBA\d{3,4}", cs) and set(path) <= airports
                           and len(set(path)) == len(path)
                           and any({a, b} <= WEST for a, b in zip(path, path[1:])))
            start = today.toordinal() * 23 % max(1, len(spare))
            covered = {fn for fn, age in jobs if age == 1}
            jobs.extend([fn, 1] for fn in spare[start:] + spare[:start] if fn not in covered)
        return jobs[:144]
    pairs = pair_pool(source, index, airports, today)
    # Preserve the original historical rotation even when today's live
    # pair order changes. The same daily caps and lookback slots apply.
    active = _active_pairs(source, pairs, directory, today - timedelta(days=1), airports) if 1 in days else ()
    jobs = [[p, 1] for p in active]
    # Reserve dated airport searches even where there was no radar contact.
    history = []
    for i in range(min(36, len(pairs))):
        age = 2 + (today.toordinal() + i) % 6
        if age in days:
            history.append([pairs[i], age])
    # Share the existing historical slots with timed leads. Rotate the
    # retained airport pairs over the six-day cycle, including dark routes.
    gaps = historical_gaps(source, days, directory, index, airports)
    displaced = []
    offset = (today.toordinal() // 6) % 2
    for i, _ in zip(range(offset, len(history), 2), gaps):
        displaced.append(history[i])
        history[i] = None  # Assign ranked timed leads after slot placement.
    spacing = 4 if source == "airline_3u" else 2
    for i, job in enumerate(history):
        jobs.insert(spacing*i + 3, job)
    if 1 in days:
        rows = json.loads((directory / (days[1] + ".json")).read_bytes())
        numbers = _open_numbers(source, directory, days[1], rows, index)
        # Keep the core route lookups even without a radar hit. One pass
        # by number can separately resolve both sides of an intermediate stop.
        interval = 4 if source == "airline_3u" else 3
        for i, fn in enumerate(numbers[:56]):
            jobs.insert((i + 1) * interval - 1, [fn, 1])
    # The rotating pool may itself exceed a whole day of requests. Appending
    # timed leads after it used to strand all but 18 until their dates expired.
    # Retain the core, the dated blind searches and a rotation of unseen pairs.
    stride = 4 if source == "airline_3u" else 8
    cap = 288 if source == "airline_3u" else 144
    for slot, _ in zip(range(16, cap, stride), gaps[len(displaced):]):
        jobs.insert(slot, None)
    # Consume in rank order, so the cap or an early stop never skips a
    # higher-priority dated leg in favour of a lower-ranked one.
    timed = iter(gaps)
    jobs = [job if job is not None else next(timed) for job in jobs]
    jobs.extend(displaced)
    jobs.extend(timed)
    return jobs[:cap]


def _sightings(directory, legs, extra=()):
    days = {d.date().isoformat() for leg in legs for d in (leg.departed, leg.landed)}
    def rows():
        eligible = {flight_identity(leg.number) for leg in legs}
        for item in extra:
            if item.get("flight_date") in days and flight_identity(item["flight_no"]) in eligible:
                yield item
        for day in sorted(days):
            path = directory / (day + ".json")
            if path.is_file():
                yield from json.loads(path.read_bytes())
    return radar_index(rows())


def _waiting(leg):
    return [leg.day, leg.number, leg.origin, leg.destination, leg.scheduled.isoformat(),
            leg.departed.isoformat(), leg.landed.isoformat(), leg.model]


def receipt(leg):
    return [*_waiting(leg)[1:], leg.registration]


def monitor_plan(jobs, source, today, directory):
    """Reserve a few dated retries within the existing budget for missed searches."""
    numbers = sorted(fn for fn, _, _ in history.WATCH if fn.startswith(source[-2:].upper()))
    if not numbers:
        return jobs
    shift = today.toordinal() % len(numbers)
    retry = []
    for age in range(7, 1, -1):
        day = str(today - timedelta(days=age))
        if not (directory / (day + ".json")).is_file():
            continue
        try:
            checked, arrivals = history.read_day(directory.parent / "movements", day)
        except (ValueError, OSError):
            continue
        seen = {row[0] for row in arrivals if row[:3] in history.WATCH}
        # Prefer never-checked numbers, then one recheck of a two-day-old
        # empty response. Empty is not evidence of cancellation.
        for fn in numbers[shift:] + numbers[:shift]:
            if fn not in seen and (fn not in checked or age == 2):
                retry.append([fn, age])
                break
    for i, job in enumerate(retry):
        if job in jobs:
            jobs.remove(job)
        jobs.insert(16 + 5*i, job)
    return jobs[:288 if source == "airline_3u" else 144]


def reserve_night_slots(jobs, count):
    """Keep numbered leads and monitored pairs ahead of the rotating tail."""
    if count <= 0:
        return jobs
    core = {q for entries in PRIORITY.values() for q in entries.split()}
    delayed = set()
    # Shift the low-priority end of the daily discovery pool. Its starting
    # point rotates each day. Never demote core, by-number or historical jobs.
    for i in range(len(jobs) - 1, 31, -1):
        query, age = jobs[i]
        if age == 1 and query.isalpha() and query not in core:
            delayed.add(i)
            if len(delayed) == count:
                break
    return [job for i, job in enumerate(jobs) if i not in delayed] + [jobs[i] for i in sorted(delayed)]


def save_check(state, source, day, query, legs, age):
    state.setdefault("checks", []).append((source, day, query, [receipt(leg) for leg in legs]))
    # A pair search does not prove we checked all legs by operating number.
    # These markers only suppress redundant partial-sector discovery.
    if age and not query.isalpha() and len(legs) <= 1:
        previous = state.get("number_checks", {})
        checked = previous.get(day, ())
        if query not in checked:
            state["number_checks"] = {**previous, day: [*checked, query]}
    if age != 1 or not query.isalpha():
        return
    confirmed = {leg.number for leg in legs if (leg.number, leg.origin, leg.destination) in history.WATCH}
    # A pair query may omit a stopover. Check by operating number as well,
    # once per day and only for the tracked gaps that the pair did not prove.
    jobs = state["jobs"]
    for fn in history.targets(source, query):
        job = [fn, 1]
        if fn in confirmed or job in jobs[:state["cursor"]+1]:
            continue
        if job in jobs:
            jobs.remove(job)
        jobs.insert(max(16, state["cursor"]+1), job)
        del jobs[288 if source == "airline_3u" else 144:]


def review_connections(directory, now, airports, tails, retention):
    """Index an early connection only after the same date's late flights could arrive.

    The daily observation key cannot distinguish two same-number departures
    from the same airport. Keep both clocks, but never replace the evening
    sample or attach its aircraft to the early one.
    """
    root = directory.parent / "movements"
    cutoff = str(now.date() - timedelta(days=retention)) if retention > 0 else ""
    closed = str((now - timedelta(days=1, hours=6)).date())
    ready = defaultdict(list)
    for day, item, separate in history.connections([root], cutoff, closed):
        if not separate and set(item[1:3]) <= airports:
            ready[day].append(item)
    checks, events = [], []
    for day, rows in ready.items():
        path = directory / (day + ".json")
        if not path.is_file():
            continue
        snapshot = json.loads(path.read_bytes())
        occupied = {(flight_identity(r["flight_no"]), r.get("origin")) for r in snapshot
                    if r.get("origin") and r.get("source") != "demo" and r.get("status") != PENDING}
        sightings = radar_index(snapshot)
        for row in rows:
            if row[:2] in occupied:
                continue
            fn, a, b, sched, off, on, model, _ = row
            leg = Leg("airline_cz", fn, a, b, *map(datetime.fromisoformat, (sched, off, on)), model)
            checks.append((leg.source, day, fn, [receipt(leg)]))
            if event := identify(leg, sightings, tails, now):
                events.append(event)
    history.store(root, checks, now, retention)
    return events


def review_saved(directory, day, airports, tails, now, extra_sightings=()):
    """Revisit dated receipts after the short public lookup window closes."""
    _, receipts = history.read_day(directory.parent / "movements", day)
    path = directory / (day + ".json")
    if not receipts or not path.is_file():
        return []
    rows = json.loads(path.read_bytes())
    known = {(r["flight_no"], r.get("origin"), r.get("destination")) for r in rows
             if r.get("flight_date") == day and r.get("registration") and r.get("source") != "demo"
             and r.get("status") != PENDING and r.get("actual_aircraft") not in (None, "", "UNKNOWN")}
    # Do not choose among conflicting aircraft, endpoints or times.
    groups = defaultdict(list)
    for item in receipts:
        groups[item[:2]].append(item)
    legs = []
    for items in groups.values():
        if len(items) != 1 or items[0][:3] in known:
            continue
        fn, a, b, sched, dep, arr, model, tail = items[0]
        if a in airports and b in airports and datetime.fromisoformat(arr) <= now:
            legs.append(Leg("airline_" + fn[:2].lower(), fn, a, b,
                            *map(datetime.fromisoformat, (sched, dep, arr)), model, tail))
    sightings = _sightings(directory, legs, extra_sightings)
    return [event for leg in legs if (event := identify(leg, sightings, tails, now))]


def retry_waiting(source, state, now, directory, airports, tails, events):
    """Revisit one day of timed movements per hour as delayed radar archives arrive."""
    today = now.date()
    earliest = (today - timedelta(days=7)).isoformat()
    pending = {}
    for item in state.get("untyped", []):
        try:
            day, fn, a, b, sched, dep, arr, model = item
            if (not earliest <= day <= str(today) or {a, b} - airports or a == b
                    or not re.fullmatch(source[-2:].upper() + r"\d{3,4}", fn)):
                continue
            leg = Leg(source, fn, a, b, *map(datetime.fromisoformat, (sched, dep, arr)), model)
            if (leg.day == day and leg.landed <= now and isinstance(model, str)
                    and timedelta(minutes=10) <= leg.landed - leg.departed <= timedelta(hours=10)):
                pending[tuple(item[:4])] = leg
        except (ValueError, TypeError):
            continue
    hour = now.strftime("%Y-%m-%dT%H")
    if pending and state.get("review_hour") != hour:
        days = sorted({k[0] for k in pending})
        day = next((d for d in days if d > state.get("review_day", "")), days[0])
        legs = [leg for leg in pending.values() if leg.day == day]
        sightings = _sightings(directory, legs)
        for leg in legs:
            event = identify(leg, sightings, tails, now)
            if event:
                events.append(event)
                state["matched"] += 1
                pending.pop((day, leg.number, leg.origin, leg.destination))
        state.update(review_hour=hour, review_day=day)
    return pending


def _late_stopover(directory, day, numbers):
    """An unresolved signal on an earlier leg can prompt a lookup, never a tail transfer."""
    if not numbers:
        return None
    try:
        rows = json.loads((directory / (day + ".json")).read_bytes())
    except (OSError, ValueError):
        return None
    if not isinstance(rows, list):
        return None
    seen = set()
    for row in rows:
        if (not isinstance(row, dict) or row.get("flight_date") != day or row.get("source") not in RADAR
                or row.get("status") != PENDING or row.get("flight_no") not in numbers):
            continue
        fn = row["flight_no"]
        if (row.get("callsign") != flight_no_to_callsign(fn)
                or not re.fullmatch(r"B-[0-9][0-9A-Z]{3}", str(row.get("registration")))):
            continue
        try:
            at = datetime.fromisoformat(row["captured_at"])
        except (KeyError, ValueError, TypeError):
            continue
        if not at.tzinfo:
            continue
        local = at.astimezone(BJT)
        if str(local.date()) == day and local.hour >= 16:
            seen.add(fn)
    return next((fn for fn in numbers if fn in seen), None)


async def collect(client, source, state, now, directory, index, airports, tails, events):
    """Retain successful checks and rows even if a later query times out."""
    if not tails or not directory:
        return
    today = now.date()
    night = state.get("overnight", {})
    if night.get("day") != str(today):
        night = {}
    early = now.hour < 2
    if early:
        previous = state.get("today_watch") or {}
        number = western_watch.closing_flight(source, now, directory, airports, previous, night)
        if not number:
            leads = western_watch.late_numbers(source, now, directory, airports, previous, night)
            number = _late_stopover(directory, str(today - timedelta(days=1)), leads)
            if number:
                night = dict(night, radar_checks=[*night.get("radar_checks", []), number])
        if number:
            # Copy the queue: the preceding status can still own its list.
            night = dict(night, day=str(today), cursor=night.get("cursor", 0),
                         attempts=0, jobs=[*night.get("jobs", []), [number, 1]])
            state["overnight"] = night
    if early and not night.get("jobs"):
        return
    state.update(awaiting=0, matched=0)
    if not early and state.get("day") != str(today):
        jobs = plan(source, today, directory, index, airports)
        jobs = monitor_plan(jobs, source, today, directory)
        cap = western_watch.capacity(source)
        jobs = reserve_night_slots(jobs, len(jobs) + night.get("cursor", 0) - cap)
        state.update(day=str(today), jobs=jobs, cursor=0, attempts=0)
        cutoff = str(today - timedelta(days=7))
        state["number_checks"] = {d: v for d, v in state.get("number_checks", {}).items() if d >= cutoff}
    watch = None
    if not early and source in western_watch.PAIRS:
        watch = state.get("today_watch") or {}
        if watch.get("day") != str(today):
            used = state["cursor"] + state.get("attempts", 0) + night.get("requests", night.get("cursor", 0))
            watch = western_watch.start(source, today, directory, airports, watch, used)
            state["today_watch"] = watch
            if not state["cursor"]:
                state["jobs"] = western_watch.promote(state["jobs"], watch)
                if source == "airline_3u":
                    # Keep timed, numbered and core queries ahead of rotating
                    # discovery when sharing two calls per sweep with live work.
                    jobs = state["jobs"]
                    over = len(jobs) + used + len(watch["pending"]) + 8 - western_watch.capacity(source)
                    state["jobs"] = reserve_night_slots(jobs, over)
        if now.hour >= 6:
            watch.pop("previous_departures", None)
        if source != "airline_3u":
            # In-flight upgrades can inherit an older checkpoint with no carrier.
            watch["source"] = source
            western_watch.extend_before_first_poll(source, watch, airports, state["cursor"])
            western_watch.prioritize_tv_departures(source, now, directory, state)
            western_watch.review_gaps(source, today, directory, airports, state)
        review_partial_sectors(source, state, today, directory, airports)
        if source != "airline_3u":
            prioritize_stopovers(source, state, now, directory, airports)
            western_watch.afternoon(source, directory, now, watch)
    pending = retry_waiting(source, state, now, directory, airports, tails, events)
    state["untyped"] = [_waiting(v) for v in pending.values()]
    queue = night if early else state
    start = queue["cursor"]
    limit = 2 if source == "airline_3u" else 1
    # The same cap applies even if pushes trigger extra daytime sweeps.
    jobs = queue["jobs"][start:start + limit]
    if watch is not None:
        due = western_watch.due(watch, now)
        # A live lookup replaces one historical slot, never both on a
        # two-query board. Reserve later polls even on push-triggered runs.
        minute = now.hour * 60 + now.minute
        gap = minute - watch.get("last_sweep_minute", minute)
        watch["last_sweep_minute"] = minute
        # On slow days a missed ten-minute sweep can starve yesterday's
        # searches. Use the *second* board slot only behind a live check.
        # Do not raise the per-sweep ceiling, accelerate retries or use
        # tomorrow's allowance. On the normal cadence nothing changes.
        if (limit == 1 and len(due) == 1 and gap >= 20 and now.hour >= 10
                and start < western_watch.BASE_HISTORY and not queue.get("attempts")):
            limit = 2
        spare = western_watch.history_room(watch, now)
        keep = max(0, min(limit - len(due), spare))
        jobs = [(query, 0) for query in due] + jobs[:keep]
    for query, age in jobs:
        if age and watch is not None and not western_watch.history_room(watch, now):
            break  # a live reply may just have reserved the last slot for a delay
        if state["checked"]:
            await asyncio.sleep(2)
        day = (today - timedelta(days=age)).isoformat()
        if watch is not None:
            watch["used"] += 1
        elif early:
            night["requests"] = night.get("requests", night["cursor"]) + 1
        try:
            payload = await request_status(client, source, query, day)
            legs = parse(source, payload, query, day, airports, now)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, asyncio.CancelledError):
            if age == 0:
                western_watch.record(watch, now, query, None)
                raise
            # One repeated failure must not pin every later airport to the
            # same broken query. The outer per-host backoff still applies.
            queue["attempts"] = queue.get("attempts", 0) + 1
            if queue["attempts"] >= 2:
                queue["cursor"] += 1
                queue["attempts"] = 0
            raise
        if age == 0:
            airborne = note_departures(watch, source, payload, query, now)
            clocks = western_watch.pending_times(source, payload, query, day)
            western_watch.record(watch, now, query, len(legs), bool(clocks))
            western_watch.follow_delays(watch, now, query, clocks, airborne=airborne)
        else:
            queue["attempts"] = 0
        save_check(state, source, day, query, legs, age)
        if watch is not None and age == 1:
            western_watch.record_gap(watch, query, day, legs)
        if watch is not None and age:
            for kind in ("stopover_review", "partial_review"):
                review = watch.get(kind)
                if review and [query, age] in review["selected"] and [query, age] not in review["checked"]:
                    review["checked"].append([query, age])
        if source == "airline_cz" and legs:
            state.setdefault("cz_codes", []).extend(fleet_codes(payload, legs))
            if onward := cz_connection(payload, query, legs, airports, now):
                state.setdefault("connections", []).append(
                    (source, onward.day, query, [receipt(onward)]))
        sightings = _sightings(directory, legs) if any(not leg.registration for leg in legs) else {}
        for leg in legs:
            event = identify(leg, sightings, tails, now)
            key = (leg.day, leg.number, leg.origin, leg.destination)
            if event:
                events.append(event)
                state["matched"] += 1
                pending.pop(key, None)
            else:
                state["awaiting"] += 1
                # Older arrivals are retried from the durable 14-day movement store.
                if not leg.registration and age <= 7:
                    pending[key] = leg
        state["untyped"] = [_waiting(v) for v in pending.values()]
        state["received"] += len(legs)
        state["checked"] += 1
        if age != 0:
            queue["cursor"] += 1
