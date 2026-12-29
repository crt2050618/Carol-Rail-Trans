"""Recover missing mainland observations from daily adsb.lol readsb releases."""
import asyncio
import gzip
import json
from backend.flight_dedupe import deduplicate
from backend.flight_legs import PENDING, apply_evidence, distance, mark_unresolved, merge_radar_times
import re
import subprocess
import tarfile
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import httpx

import archive_regional
from backend.aviation_ref import extract_airline_iata, get_airline_info, normalize_aircraft_code, normalize_flight_no
from backend.services.cloud_git import read_rows, save_rows, write_snapshot
from backend.services.collector import is_valid_commercial_callsign
from backend.services.providers import Tar1090AircraftIndex, VrsBulkRouteIndex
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


def trace_leg(point, path, positions, ts, departures, cs):
    """Require a low climb and a later low descent at adjacent, distinct airports."""
    lat, lon, altitude, speed, rate = point[1], point[2], point[3], point[4], point[7]
    if (not all(isinstance(v, (int, float)) for v in (lat, lon, altitude, speed, rate))
            or not 60 < speed <= 330 or abs(rate) < 250):
        return None
    near = [code for code in path if code in positions
            and -500 < altitude - positions[code][2] < 6000
            and distance((lat, lon), positions[code]) <= 32]
    if len(near) != 1:
        return None
    i = path.index(near[0])
    if rate > 0:
        departures[cs] = (i, ts)
        return None
    start = departures.get(cs)
    if not start or start[0] + 1 != i:
        return None
    km = distance(positions[path[i-1]], positions[path[i]])
    hours = (ts - start[1]) / 3600
    if max(1/6, (km-64)/1150) <= hours <= min(8, km/360 + 0.75):
        del departures[cs]
        return path[i-1], path[i], start[1]
    return None


def named_points(trace, itinerary):
    """Only use a sparse fix bracketed by the same callsign on this aircraft."""
    previous, anchor, sparse = "", 0, []
    for point in trace:
        if len(point) < 8 or not isinstance(point[0], (float, int)):
            previous, sparse = "", []
            continue
        details = point[8] if len(point) > 8 else None
        if details is None:
            if (previous and 0 < point[0] - anchor < 90 and point[3] != "ground"
                    and len(sparse) < 64 and (not sparse or point[0] > sparse[-1][0])):
                sparse.append(point)
            else:
                previous, sparse = "", []
            continue
        cs = (details.get("flight") or "").strip().upper() if isinstance(details, dict) else ""
        if (sparse and cs == previous and sparse[-1][0] < point[0] <= anchor + 90
                and point[3] != "ground" and itinerary and len(itinerary(cs) or ()) > 2):
            for fix in sparse:
                yield cs, fix
        previous, anchor, sparse = "", point[0], []
        if cs and is_valid_commercial_callsign(cs):
            if point[3] != "ground":
                previous = cs
            yield cs, point


def trace_hits(data, lookup, airports):
    hx = data.get("icao", "").upper()
    model = normalize_aircraft_code(data.get("t"))
    if not re.fullmatch("[0-9A-F]{6}", hx) or not re.fullmatch("[A-Z0-9]{2,4}", model):
        return
    index = getattr(lookup, "__self__", None)
    itinerary = getattr(index, "itinerary", None)
    seen, departures, unassigned, samples = {}, {}, {}, {}
    for cs, p in named_points(data.get("trace", []), itinerary):
        if not (isinstance(p[3], (float, int)) and p[3] > 0 and isinstance(p[4], (float, int)) and p[4] > 60):
            continue
        ts = data["timestamp"] + p[0]
        if cs.startswith(("CSN", "TBA")) and data.get("r") and len(p) > 8 and isinstance(p[8], dict):
            # Save an actual named point per five minutes. One late fix
            # cannot identify the aircraft on an earlier leg of a stopover.
            day = datetime.fromtimestamp(ts, BJT).date()
            samples.setdefault((cs, day), {}).setdefault(int(ts // 300), int(ts))
        path = itinerary(cs) if itinerary else None
        traced = path and len(path) > 2
        if traced:
            if not airports.intersection(path):
                continue
            observed_at = datetime.fromtimestamp(ts, BJT)
            unassigned.setdefault((cs, observed_at.date()), observed_at)
            leg = trace_leg(p, path, index.positions, ts, departures, cs)
            if not leg:
                continue
            hit, ts = leg[:2], leg[2]
        else:
            hit = lookup(cs)
        if not hit or not airports.intersection(hit):
            continue
        when = datetime.fromtimestamp(ts, BJT)
        key = cs, when.date(), hit[0]
        if key in seen:
            continue
        fn = normalize_flight_no(cs)
        airline = extract_airline_iata(fn)
        seen[key] = dict(flight_no=fn, callsign=cs, airline_iata=airline,
                   airline_name=get_airline_info(airline)["name_zh"], origin=hit[0], destination=hit[1],
                   actual_aircraft=model, registration=data.get("r") or "", icao_hex=hx,
                   flight_date=when.date().isoformat(), source="adsb_trace" if traced else "adsb_lol", capture_method="archive",
                   captured_at=when.isoformat(timespec="seconds"))
    for (cs, day), when in unassigned.items():
        if any(key[:2] == (cs, day) for key in seen):
            continue
        fn = normalize_flight_no(cs)
        airline = extract_airline_iata(fn)
        seen[cs, day, ""] = dict(flight_no=fn, callsign=cs, airline_iata=airline,
                   airline_name=get_airline_info(airline)["name_zh"], origin="", destination="",
                   actual_aircraft=model, registration=data.get("r") or "", icao_hex=hx,
                   flight_date=day.isoformat(), source="adsb_lol", capture_method="archive",
                   status=PENDING, captured_at=when.isoformat(timespec="seconds"))
    for (cs, day, _), row in seen.items():
        if (cs, day) in samples:
            stamps = sorted(samples[cs, day].values())
            row["radar_times"] = [[stamp, "adsb_lol"] for stamp in stamps
                                  if stamp != int(datetime.fromisoformat(row["captured_at"]).timestamp())]
        yield row


def read_archive(stream, lookup, airports, aircraft=None):
    rows = []
    index = getattr(lookup, "__self__", None)
    extra = []
    with tarfile.open(fileobj=stream, mode="r|", bufsize=1024 * 1024) as tar:
        for m in tar:
            if not m.isfile() or not re.search(r"/trace_full_[0-9a-fA-F]{6}\.json(?:\.gz)?$", m.name):
                continue
            if m.size > 8_000_000:
                continue
            with gzip.GzipFile(fileobj=tar.extractfile(m)) as f:
                head = f.read(512)
                # B- includes mainland, Taiwan and Hong Kong registered aircraft.
                domestic = re.search(rb'"(?:r"\s*:\s*"B-|icao"\s*:\s*"(?:78|79|7a|7b|899))', head, re.I)
                if not domestic and not (aircraft and archive_regional.regional_header(head)):
                    continue
                raw = head + f.read(32_000_000)
            if len(raw) < 32_000_000:
                try:
                    data = json.loads(raw)
                except (UnicodeError, ValueError):
                    if domestic:
                        raise
                    continue
                if domestic:
                    rows.extend(trace_hits(data, lookup, airports))
                if aircraft and index:
                    try:
                        extra.extend(archive_regional.trace_rows(data, index, airports, aircraft))
                    except (AttributeError, TypeError, KeyError, ValueError, OverflowError, OSError):
                        continue
    if not rows:
        raise ValueError("No mainland traces in archive")
    return rows + extra


def daily(client, day, lookup, airports, aircraft=None):
    path = CACHE / f"legs-{day}.json"
    if path.exists():
        return json.loads(path.read_bytes())
    tag = f"v{day:%Y.%m.%d}-planes-readsb-prod-0"
    root = f"https://github.com/adsblol/globe_history_{day.year}/releases"
    res = client.get(f"{root}/expanded_assets/{tag}")
    if res.status_code == 404 and day == datetime.now(BJT).date() - timedelta(days=1):
        # The UTC day closes at 08:00 Beijing time. Publication can take hours.
        return None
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
        rows = read_archive(stream, lookup, airports, aircraft)
    CACHE.mkdir(exist_ok=True, parents=True)
    if aircraft:
        # This is an evidence cache, not a published snapshot. Preserve
        # conflicting aircraft so subsequent replays reject the same cases.
        write_snapshot(path, json.dumps(rows, ensure_ascii=False, separators=(",", ":")))
    print(day, len(rows), "airborne matches", flush=True)
    return rows


def merge(rows, candidates, day):
    # Refuse to choose between conflicting aircraft for the same segment.
    verified = {}
    for r in candidates:
        if r["flight_date"] == day and r.get("source") == "adsb_trace":
            key = (r["flight_no"], r["origin"])
            previous = verified.setdefault(key, r)
            if previous and any(previous.get(k) != r.get(k) for k in ("destination", "icao_hex", "actual_aircraft")):
                verified[key] = None
    result = apply_evidence(rows, [r for r in verified.values() if r])
    keys = {(r["flight_no"], r["origin"]): i for i, r in enumerate(result)}
    known = {key[0] for key in keys}
    for r in sorted(candidates, key=lambda x: (x.get("status") == PENDING, x["captured_at"])):
        if r["flight_date"] != day or r.get("source") == "adsb_trace":
            continue
        key = (r["flight_no"], r["origin"])
        i = keys.get(key, keys.get((key[0], "")))
        if i is not None:
            result[i] = merge_radar_times(result[i], r)
            continue
        if r.get("status") == PENDING and key[0] in known:
            continue
        keys[key] = len(result)
        result.append(r)
        known.add(key[0])
    return sorted(deduplicate(result), key=lambda r: (r["flight_no"], r["origin"]))


def report(day, before, after, airports, reference):
    def keys(rows):
        return {(r["flight_no"], r["origin"], r["destination"]) for r in rows
                if r.get("status") != PENDING and r.get("source") in AUTO and r.get("actual_aircraft") not in (None, "", "UNKNOWN")}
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
    previous = json.loads(dest.read_bytes()) if dest.exists() else {}
    last = previous.get("day")
    today = datetime.now(BJT).date()
    day = next_day(today, last)
    # Recheck the latest legacy archive once on upgrade. Reuse both UTC
    # caches in the next normal run. Do not advance or roll back the date.
    review = (not day and last == (today - timedelta(days=1)).isoformat()
              and previous.get("leg_version", 0) < 4)
    if review:
        day = today - timedelta(days=1)
    elif not day:
        return
    label = day.isoformat()
    for cached in CACHE.glob("legs-????-??-??.json"):
        if cached.stem[5:] < (day - timedelta(days=1)).isoformat():
            cached.unlink()
    index = VrsBulkRouteIndex()
    if not asyncio.run(index.load(timeout=60)):
        raise RuntimeError("No route index")
    airports = mainland_airports(index.cache_dir / "airports.csv")
    tar = Tar1090AircraftIndex()
    if not asyncio.run(tar.load(timeout=60)):
        print("::warning::Aircraft registry unavailable. Retaining the original mainland archive pass.")
        if review:
            return
    with httpx.Client(follow_redirects=True, timeout=90) as client:
        candidates = daily(client, day, index.lookup, airports, tar.aircraft)
        if candidates is None:
            print(f"::notice::{day} UTC archive has not been published. Keeping coverage unchanged for retry.")
            return
        candidates += daily(client, day - timedelta(days=1), index.lookup, airports, tar.aircraft)
        try:
            ref = hk_reference(client, label, airports)
        except (httpx.HTTPError, ValueError, KeyError):
            ref = set()
    subprocess.run(["git", "pull", "--rebase", "origin", "main"], check=True)
    current = json.loads(dest.read_bytes()) if dest.exists() else {}
    if current.get("day", "") >= label and not (review and current == previous):
        return
    path = ROOT / "flights" / (label + ".json")
    before = read_rows(path.read_bytes(), label) if path.exists() else []
    if review and not before:
        raise ValueError("Missing snapshot during archive review")
    extra = [r for r in candidates if r.get("capture_method") in archive_regional.METHODS]
    regular = [r for r in candidates if r.get("capture_method") not in archive_regional.METHODS]
    after = (before if review and previous.get("leg_version") == 3
             else merge(mark_unresolved(before, index), regular, label))
    if extra:
        adjacent = []
        for delta in (-1, 1):
            other = path.with_name((day + timedelta(days=delta)).isoformat() + ".json")
            if other.exists():
                adjacent.extend(read_rows(other.read_bytes(), other.stem))
        after = archive_regional.append_verified(after, extra, label, adjacent)
        after.sort(key=lambda r: (r["flight_no"], r["origin"]))
    stats = report(label, before, after, airports, ref)
    stats["leg_version"] = 4 if tar.aircraft else 3
    for method in archive_regional.METHODS:
        stats[method] = sum(r.get("capture_method") == method for r in after)
    stats["traced_segments"] = sum(r.get("source") == "adsb_trace" for r in after)
    stats["added"] = len(after) - len(before)
    if review:
        stats["prior_report"] = previous
    save_rows(path, after)
    dest.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print(stats)


if __name__ == "__main__":
    main()
