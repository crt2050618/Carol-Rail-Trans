"""Recover missing mainland observations from daily adsb.lol readsb releases."""
import asyncio
import gzip
import json
from backend.flight_dedupe import deduplicate
import re
import subprocess
import tarfile
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from backend.aviation_ref import extract_airline_iata, get_airline_info, normalize_aircraft_code, normalize_flight_no
from backend.services.cloud_git import read_rows, save_rows
from backend.services.collector import is_valid_commercial_callsign
from backend.services.providers import VrsBulkRouteIndex
from radar_buffer import AUTO, BJT, automatic_counts, mainland_airports

ROOT = Path("cloud_data")
CACHE = Path("data/vrs_cache/archive")
HKG = "https://www.hongkongairport.com/flightinfo-rest/rest/flights/past"
ROUTES = [("PEK", "SHA"), ("PEK", "CAN"), ("SHA", "SZX"), ("CTU", "PEK"), ("CAN", "CTU")]


def hk_keys(groups, day, arrival, airports):
    keys = set()
    for group in groups:
        if group["date"] != day or group["arrival"] != arrival:
            continue
        for item in group["list"]:
            ends = item.get("origin" if arrival else "destination", [])
            if len(ends) != 1 or ends[0] not in airports or not item.get("flight"):
                continue
            if not (item.get("status") or "").startswith(("At gate ", "Landed ") if arrival else "Dep "):
                continue
            # Airport lists the operating number first, followed by marketing codes.
            fn = normalize_flight_no(item["flight"][0]["no"])
            if fn:
                keys.add((fn, ends[0], "HKG") if arrival else (fn, "HKG", ends[0]))
    return keys


def hk_reference(client, day, airports):
    keys = set()
    for arrival in (False, True):
        res = client.get(HKG, params={"date": day, "lang": "en", "cargo": "false",
                                      "arrival": str(arrival).lower()})
        res.raise_for_status()
        side = hk_keys(res.json(), day, arrival, airports)
        if not side:
            return set()
        keys.update(side)
    return keys


def trace_hits(data, lookup, airports):
    hx = data.get("icao", "").upper()
    model = normalize_aircraft_code(data.get("t"))
    if not re.fullmatch("[0-9A-F]{6}", hx) or not re.fullmatch("[A-Z0-9]{2,4}", model):
        return
    seen = set()
    for p in data.get("trace", []):
        if len(p) < 9 or not isinstance(p[8], dict):
            continue
        cs = (p[8].get("flight") or "").strip().upper()
        if not cs or cs in seen or not is_valid_commercial_callsign(cs):
            continue
        if not (isinstance(p[3], (float, int)) and p[3] > 0 and isinstance(p[4], (float, int)) and p[4] > 60):
            continue
        hit = lookup(cs)
        if not hit or not airports.intersection(hit):
            continue
        seen.add(cs)
        when = datetime.fromtimestamp(data["timestamp"] + p[0], BJT)
        fn = normalize_flight_no(cs)
        airline = extract_airline_iata(fn)
        yield dict(flight_no=fn, callsign=cs, airline_iata=airline,
                   airline_name=get_airline_info(airline)["name_zh"], origin=hit[0], destination=hit[1],
                   actual_aircraft=model, registration=data.get("r") or "", icao_hex=hx,
                   flight_date=when.date().isoformat(), source="adsb_lol", capture_method="archive",
                   captured_at=when.isoformat(timespec="seconds"))


def read_archive(stream, lookup, airports):
    rows = []
    with tarfile.open(fileobj=stream, mode="r|", bufsize=1024 * 1024) as tar:
        for m in tar:
            if not m.isfile() or not re.search(r"/trace_full_[0-9a-fA-F]{6}\.json(?:\.gz)?$", m.name):
                continue
            if m.size > 8_000_000:
                continue
            with gzip.GzipFile(fileobj=tar.extractfile(m)) as f:
                head = f.read(512)
                # B- includes mainland, Taiwan and Hong Kong registered aircraft.
                if not re.search(rb'"(?:r"\s*:\s*"B-|icao"\s*:\s*"(?:78|79|7a|7b|899))', head, re.I):
                    continue
                raw = head + f.read(32_000_000)
            if len(raw) < 32_000_000:
                rows.extend(trace_hits(json.loads(raw), lookup, airports))
    if not rows:
        raise ValueError("No mainland traces in archive")
    return rows


def daily(client, day, lookup, airports):
    path = CACHE / f"{day}.json"
    if path.exists():
        return json.loads(path.read_bytes())
    tag = f"v{day:%Y.%m.%d}-planes-readsb-prod-0"
    root = f"https://github.com/adsblol/globe_history_{day.year}/releases"
    res = client.get(f"{root}/expanded_assets/{tag}")
    res.raise_for_status()
    names = sorted(set(re.findall(re.escape(tag) + r'\.tar\.a[a-z](?=")', res.text)))
    if not names:
        raise ValueError(f"No archive parts for {tag}")
    with tempfile.TemporaryFile() as stream:
        for name in names:
            print("Downloading", name, flush=True)
            with client.stream("GET", f"{root}/download/{tag}/{name}") as part:
                if part.status_code != 200:
                    raise RuntimeError(f"{name}: HTTP {part.status_code}")
                for chunk in part.iter_bytes(1024 * 1024):
                    stream.write(chunk)
        stream.seek(0)
        rows = read_archive(stream, lookup, airports)
    CACHE.mkdir(exist_ok=True, parents=True)
    save_rows(path, rows)
    print(day, len(rows), "airborne matches", flush=True)
    return rows


def merge(rows, candidates, day):
    keys = {(r["flight_no"], r["origin"]) for r in rows}
    result = list(rows)
    for r in sorted(candidates, key=lambda x: x["captured_at"]):
        key = (r["flight_no"], r["origin"])
        if r["flight_date"] == day and key not in keys and (key[0], "") not in keys:
            result.append(r)
            keys.add(key)
    return sorted(deduplicate(result), key=lambda r: (r["flight_no"], r["origin"]))


def report(day, before, after, airports, reference):
    def keys(rows):
        return {(r["flight_no"], r["origin"], r["destination"]) for r in rows
                if r.get("source") in AUTO and r.get("actual_aircraft") not in (None, "", "UNKNOWN")}
    left, right = keys(before), keys(after)
    def route(n, pair):
        return sum(k[1:] == pair for k in n)
    return dict(day=day, before=automatic_counts(before, airports), after=automatic_counts(after, airports),
                hkg_total=len(reference), hkg_before=len(reference & left), hkg_after=len(reference & right),
                routes={"-".join(p): [route(left, p), route(right, p)] for p in ROUTES})


def next_day(today, last):
    yesterday = today - timedelta(days=1)
    if not last:
        return yesterday
    start = max(datetime.fromisoformat(last).date() + timedelta(days=1), today - timedelta(days=29))
    return start if start <= yesterday else None


def main():
    dest = ROOT / "coverage.json"
    last = json.loads(dest.read_bytes()).get("day") if dest.exists() else None
    day = next_day(datetime.now(BJT).date(), last)
    if not day:
        return
    label = day.isoformat()
    for cached in CACHE.glob("????-??-??.json"):
        if cached.stem < (day - timedelta(days=1)).isoformat():
            cached.unlink()
    index = VrsBulkRouteIndex()
    if not asyncio.run(index.load(timeout=60)):
        raise RuntimeError("No route index")
    airports = mainland_airports(index.cache_dir / "airports.csv")
    with httpx.Client(follow_redirects=True, timeout=90) as client:
        candidates = daily(client, day, index.lookup, airports) + daily(client, day - timedelta(days=1), index.lookup, airports)
        try:
            ref = hk_reference(client, label, airports)
        except (httpx.HTTPError, ValueError, KeyError):
            ref = set()
    subprocess.run(["git", "pull", "--rebase", "origin", "main"], check=True)
    if dest.exists() and json.loads(dest.read_bytes()).get("day", "") >= label:
        return
    path = ROOT / "flights" / (label + ".json")
    before = read_rows(path.read_bytes(), label) if path.exists() else []
    after = merge(before, candidates, label)
    stats = report(label, before, after, airports, ref)
    stats["added"] = len(after) - len(before)
    save_rows(path, after)
    dest.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print(stats)


if __name__ == "__main__":
    main()
