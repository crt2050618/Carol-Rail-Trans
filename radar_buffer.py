"""Replay recent airborne observations, independent of Actions schedule delays."""
from __future__ import annotations

import asyncio
import csv
import re
from datetime import datetime, timedelta, timezone

import httpx

from backend.aviation_ref import (extract_airline_iata, get_airline_info,
                                  normalize_aircraft_code, normalize_flight_no)
from backend.services.collector import is_valid_commercial_callsign
from backend.services.cloud_git import read_rows, save_rows

URL = "https://aeropattern-radar.cloud-auth-worker.workers.dev"
BJT = timezone(timedelta(hours=8))
AUTO = {"adsb_lol", "adsb_fi", "opensky", "airplanes_live"}


def mainland_airports(path):
    if not path.exists():
        return set()
    with path.open(encoding="utf-8-sig") as stream:
        return {code for r in csv.DictReader(stream) if r["CountryISO2"] == "CN"
                for code in (r["IATA"], r["ICAO"]) if code}


def automatic_counts(rows, airports):
    if not airports:
        return {}
    domestic = international = 0
    for r in rows:
        if (r.get("source") not in AUTO or not r.get("origin") or not r.get("destination")
                or r.get("actual_aircraft") in (None, "", "UNKNOWN")):
            continue
        endpoints = int(r["origin"] in airports) + int(r["destination"] in airports)
        domestic += endpoints == 2
        international += endpoints == 1
    return {"mainland_auto_today": domestic + international, "domestic_auto_today": domestic}


async def download(now, previous):
    # Repeat incomplete hours: late KV replication and temporary failures are normal.
    end = int(now.timestamp() // 3600)
    completed = set(previous.get("buffer_complete_hours", [])) & set(range(end - 24, end))
    samples = []
    failures = 0
    sem = asyncio.Semaphore(4)
    async with httpx.AsyncClient(timeout=8) as client:
        async def fetch(hour):
            nonlocal failures
            try:
                async with sem:
                    res = await client.get(f"{URL}/{hour}")
                    res.raise_for_status()
                data = res.json()["samples"]
                slots = set()
                for item in data:
                    at = item["at"] / 1000
                    if not 0 <= now.timestamp() - at <= 86400 or not isinstance(item["rows"], list):
                        continue
                    source = item.get("source", "adsb_lol")
                    if source not in ("adsb_lol", "adsb_fi"):
                        continue
                    samples.append((at, item["rows"], source))
                    slots.add(int(at // 240))
                if len(slots) == 15 and hour < end:
                    completed.add(hour)
            except (httpx.HTTPError, KeyError, ValueError, TypeError):
                failures += 1

        await asyncio.gather(*(fetch(h) for h in range(end, end - 25, -1) if h not in completed))
    return samples, {"buffer_complete_hours": sorted(completed), "buffer_failed_hours": failures,
                     "buffer_samples_read": len(samples)}


def replay(samples, directory, today, current, vrs, airports, cache):
    """Fill holes only. Never replace a live or manually verified aircraft."""
    days = {today: current}
    changed = set()
    added = routed = 0
    for ts, rows, source in sorted(samples, key=lambda x: x[0], reverse=True):
        when = datetime.fromtimestamp(ts, BJT)
        day = when.date().isoformat()
        for item in rows:
            if not isinstance(item, list) or len(item) != 4 or not all(isinstance(x, str) for x in item):
                continue
            cs, ac, reg, hx = item
            if (not is_valid_commercial_callsign(cs) or not re.fullmatch("[A-Z0-9]{2,4}", ac)
                    or not re.fullmatch("[0-9a-fA-F]{6}", hx) or not re.fullmatch("[A-Z0-9-]{0,12}", reg)):
                continue
            hit = vrs.lookup(cs)
            known = cache.get(cs, {})
            if not hit and known.get("found"):
                hit = (known.get("origin"), known.get("destination"))
            if not hit:
                continue
            origin, dest = hit
            if not origin or not dest or (origin not in airports and dest not in airports):
                continue
            if day not in days:
                path = directory / f"{day}.json"
                old = read_rows(path.read_bytes(), day) if path.exists() else []
                days[day] = {f"{r['flight_no']}|{r.get('origin', '')}": r for r in old}
                if len(days[day]) != len(old):
                    raise ValueError("Duplicate snapshot keys")
            records = days[day]
            fn = normalize_flight_no(cs)
            key = f"{fn}|{origin}"
            if key in records:
                continue
            unknown = records.get(f"{fn}|")
            if unknown:
                if (unknown.get("callsign") != cs or unknown.get("source") not in AUTO
                        or unknown.get("destination") not in ("", None, dest)):
                    continue
                records.pop(f"{fn}|")
                records[key] = dict(unknown, origin=origin, destination=dest)
                routed += 1
            else:
                airline = extract_airline_iata(fn)
                records[key] = dict(flight_no=fn, callsign=cs, airline_iata=airline,
                                    airline_name=get_airline_info(airline)["name_zh"],
                                    flight_date=day, origin=origin, destination=dest,
                                    actual_aircraft=normalize_aircraft_code(ac), registration=reg,
                                    icao_hex=hx.upper(), source=source,
                                    captured_at=when.isoformat(timespec="seconds"))
                added += 1
            changed.add(day)
    for day in changed - {today}:
        records = days[day]
        save_rows(directory / f"{day}.json", [records[k] for k in sorted(records)])
    return {"buffer_added": added, "buffer_routes_filled": routed}
