"""Recover missing aircraft and verified flight legs from daily adsb.lol readsb releases."""
import asyncio
import gzip
import hashlib
import json
from backend.flight_dedupe import deduplicate, leg_key
from backend.flight_legs import PENDING, apply_evidence, distance, keep_radar_times, mark_unresolved, merge_radar_times
import re
import subprocess
import tarfile
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx

import archive_regional
from archive_terminal import TerminalIndex
import western_feed
import western_tracks
from archive_schedule import (RECEIPT_WINDOW, VERSION, WINDOW, alternatives, next_day,
                              publish_report, select_day, verified_ahead)
from backend.aviation_ref import (AIRCRAFT_TYPES, REGIONAL_TYPES, extract_airline_iata, flight_identity,
                                  flight_no_to_callsign, get_airline_info, matching_airframe, normalize_aircraft_code,
                                  normalize_flight_no, normalize_registration)
from movement_feed import tail_index
from backend.services.cloud_git import read_rows, save_rows, write_snapshot
from backend.services.collector import is_valid_commercial_callsign
from backend.services.providers import Tar1090AircraftIndex, VrsBulkRouteIndex
from radar_buffer import AUTO, BJT, automatic_counts, mainland_airports

ROOT = Path("cloud_data")
CACHE = Path("data/vrs_cache/archive")
TIMED = "archive_sighting"  # Internal aircraft evidence only, never a flight record.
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
        path = itinerary(cs) if itinerary else None
        traced = path and len(path) > 2
        details = p[8] if len(p) > 8 else None
        if (isinstance(details, dict) and data.get("r")
                and (cs.startswith(("CSN", "TBA")) or (
                    traced and keep_radar_times(cs, data["r"], True)
                    and details.get("type") == "adsb_icao" and type(details.get("nic")) is int
                    and details["nic"] >= 5 and type(p[6]) is int and not p[6] & 1))):
            # Save an actual named point per five minutes. One late fix
            # cannot identify the aircraft on an earlier leg of a stopover.
            day = datetime.fromtimestamp(ts, BJT).date()
            samples.setdefault((cs, day), {}).setdefault(int(ts // 300), int(ts))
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
        if (cs, day) in samples and keep_radar_times(cs, row.get("registration"), row.get("status") == PENDING):
            stamps = sorted(samples[cs, day].values())
            row["radar_times"] = [[stamp, "adsb_lol"] for stamp in stamps
                                  if stamp != int(datetime.fromisoformat(row["captured_at"]).timestamp())]
        yield row


def timed_sightings(data, aircraft):
    """Capture named airborne fixes even without a current standing route.

    No endpoint is inferred here. Only a matching pair of airline-reported
    actual timestamps can make an unassigned fix useful for a specific leg.
    """
    hx = (data.get("icao") or "").upper()
    tail = normalize_registration(data.get("r"))
    model = normalize_aircraft_code(data.get("t"))
    if (model not in AIRCRAFT_TYPES or not tail.startswith("B-") or not matching_airframe(aircraft.get(hx), tail, hx, model)
            or not re.fullmatch("[0-9A-F]{6}", hx)):
        return
    stamps = {}
    for p in data.get("trace", []):
        if len(p) < 9 or not isinstance(p[8], dict):
            continue
        details = p[8]
        cs = (details.get("flight") or "").strip().upper()
        if (not re.fullmatch("(?:TBA|CSN|CSC)[0-9]{3,4}", cs) or details.get("type") != "adsb_icao"
                or (details.get("nic") or 0) < 5 or not all(type(v) in (int, float) for v in p[:5])
                or not (300 <= p[3] <= 49000 and 70 <= p[4] <= 760 and -90 <= p[1] <= 90 and -180 <= p[2] <= 180)):
            continue
        ts = int(data["timestamp"] + p[0])
        day = datetime.fromtimestamp(ts, BJT).date().isoformat()
        stamps.setdefault((cs, day), {}).setdefault(ts // 120, ts)
    for (cs, day), grouped in stamps.items():
        fn = normalize_flight_no(cs)
        if flight_no_to_callsign(fn) != cs:
            continue
        first, *other = sorted(grouped.values())
        yield dict(flight_no=fn, flight_date=day, callsign=cs, registration=tail, icao_hex=hx,
                   actual_aircraft=model, source="adsb_lol", capture_method=TIMED,
                   captured_at=datetime.fromtimestamp(first, BJT).isoformat(timespec="seconds"),
                   radar_times=[[t, "adsb_lol"] for t in other])


def read_archive(stream, lookup, airports, aircraft=None):
    rows = []
    index = getattr(lookup, "__self__", None)
    terminals = TerminalIndex(index.positions) if aircraft and index and getattr(index, "positions", None) else None
    extra = []
    with tarfile.open(fileobj=stream, mode="r|", bufsize=1024 * 1024) as tar:
        for m in tar:
            match = re.search(r"/trace_full_([0-9a-fA-F]{6})\.json(?:\.gz)?$", m.name)
            if not m.isfile() or not match:
                continue
            if m.size > 8_000_000:
                continue
            with gzip.GzipFile(fileobj=tar.extractfile(m)) as f:
                head = f.read(512)
                # B- includes mainland, Taiwan and Hong Kong registered aircraft.
                domestic = re.search(rb'"(?:r"\s*:\s*"B-|icao"\s*:\s*"(?:78|79|7a|7b|899))', head, re.I)
                if not domestic and not (aircraft and archive_regional.airliner_header(head, match[1].upper(), aircraft)):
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
                        if (data.get("icao") or "").upper() != match[1].upper():
                            continue
                        if domestic:
                            extra.extend(timed_sightings(data, aircraft))
                        extra.extend(archive_regional.trace_rows(data, index, airports, aircraft, terminals))
                    except (AttributeError, TypeError, KeyError, ValueError, OverflowError, OSError):
                        continue
    if not rows:
        raise ValueError("No mainland traces in archive")
    return rows + extra


class InvalidArchivePart(ValueError):
    """An incomplete release or a damaged part must not advance the cursor."""


def archive_parts(page, tag):
    """Pair each filename with the checksum in its own GitHub release row."""
    pattern = re.compile(re.escape(tag) + r'\.tar(?:\.a[a-z])?(?=")')
    expected = set(pattern.findall(page))
    parts = {}
    for block in re.findall(r"<li\b[^>]*>(.*?)</li>", page, re.S | re.I):
        names = set(pattern.findall(block))
        if not names:
            continue
        checksums = set(re.findall(r"sha256:([0-9a-f]{64})\b", block))
        if len(names) != 1 or len(checksums) != 1 or names & parts.keys():
            raise InvalidArchivePart("Ambiguous archive manifest")
        parts[names.pop()] = checksums.pop()
    required = [tag + ".tar"] if expected == {tag + ".tar"} else [
        f"{tag}.tar.a{chr(97 + i)}" for i in range(len(expected))]
    if not expected or sorted(parts) != required:
        raise InvalidArchivePart("Missing archive parts or digests")
    return sorted(parts.items())


def _retry(operation):
    for attempt in range(3):
        try:
            return operation()
        except (httpx.TransportError, httpx.DecodingError, InvalidArchivePart, httpx.HTTPStatusError) as exc:
            if attempt == 2:
                raise
            delay = 5 * (attempt + 1)
            if isinstance(exc, httpx.HTTPStatusError):
                if exc.response.status_code not in {408, 429, 500, 502, 503, 504}:
                    raise
                wait = exc.response.headers.get("Retry-After")
                if wait:
                    if not wait.isdecimal() or int(wait) > 90:
                        raise  # wait for the existing scheduled retry
                    delay = max(delay, int(wait))
                elif exc.response.status_code == 429:
                    raise
            print("Archive retry", type(exc).__name__, "in", delay, "seconds", flush=True)
            time.sleep(delay)


def download_part(client, url, expected, stream):
    """A short read must neither duplicate bytes nor restart an earlier part."""
    offset = stream.tell()

    def receive():
        stream.seek(offset)
        stream.truncate()
        checksum = hashlib.sha256()
        with client.stream("GET", url) as part:
            part.raise_for_status()
            if part.status_code != 200:
                raise InvalidArchivePart("Incomplete archive download")
            for chunk in part.iter_bytes(1024 * 1024):
                checksum.update(chunk)
                stream.write(chunk)
        if checksum.hexdigest() != expected:
            raise InvalidArchivePart("Wrong archive digest")

    _retry(receive)


def _manifest(client, root, tag):
    response = client.get(f"{root}/expanded_assets/{tag}")
    response.raise_for_status()
    return archive_parts(response.text, tag)


def _release(client, day):
    """The tag follows the UTC data day, the repository its closing date."""
    # Both the 2024 and 2025 Dec 31 releases were published in the next
    # year's repo. Allow the original year only for the exact same UTC tag.
    closing = (day + timedelta(days=1)).year
    production = f"v{day:%Y.%m.%d}-planes-readsb-prod-0"
    for year in dict.fromkeys((closing, day.year)):
        root = f"https://github.com/adsblol/globe_history_{year}/releases"
        try:
            return root, production, _retry(lambda: _manifest(client, root, production))
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            missing = exc

    # Only use the publisher's alternate if the production tag is missing
    # and the exact set of parts is recommended. Never follow supplied URLs.
    alternate = _recommended(client, day, {})
    if not alternate:
        raise missing
    return alternate


def _recommended(client, day, indexes):
    """Validate the publisher's explicit staging recommendation for this UTC day."""
    closing = (day + timedelta(days=1)).year
    root = f"https://github.com/adsblol/globe_history_{closing}/releases"
    fallback = f"v{day:%Y.%m.%d}-planes-readsb-staging-0"
    prefix = f"{root}/download/{fallback}/"
    if closing not in indexes:
        url = f"https://raw.githubusercontent.com/adsblol/globe_history_{closing}/main/PREFERRED_RELEASES.txt"
        index = client.get(url)
        if index.status_code != 404:
            index.raise_for_status()
        indexes[closing] = index.text.splitlines() if index.status_code == 200 else []
    lines = [line.split(",") for line in indexes[closing] if line.startswith(prefix)]
    if len(lines) != 1:
        return None
    parts = _retry(lambda: _manifest(client, root, fallback))
    if sorted(lines[0]) != [prefix + name for name, _ in parts]:
        raise InvalidArchivePart("Preferred release does not match the manifest")
    return root, fallback, parts


def _cache_path(day):
    return CACHE / f"v{VERSION}-legs-{day}.json"


def ready_pair(client, first, now, ready, review):
    """Check both UTC days before downloading gigabytes or touching the cache."""
    releases = {}
    choices = [first] if review else [first, *alternatives(now, first, ready)]
    for day in choices:
        for utc in (day, day - timedelta(days=1)):
            if _cache_path(utc).is_file():
                continue
            if utc not in releases:
                try:
                    releases[utc] = _release(client, utc)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code != 404:
                        raise
                    releases[utc] = None
                    level = "notice" if utc == now.date() - timedelta(days=1) else "warning"
                    print(f"::{level}::{utc} UTC archive unavailable. Keeping date queued for retry.")
            if releases[utc] is None:
                break
        else:
            return day, releases
    return None, releases


def _western_gaps(label, rows, now):
    """Count distinct, dated, untyped CZ/TV arrivals with both ends in the west."""
    legs = western_tracks.receipts(ROOT / "flights", label, western_feed.WEST, now)
    typed = {leg_key(r, label) for r in rows if r.get("source") != "demo"
             and r.get("status") != PENDING and r.get("actual_aircraft") in AIRCRAFT_TYPES}
    return {(label, leg.number, leg.origin, leg.destination) for leg in legs} - typed


def older_receipt_pair(client, first, now, previous):
    """Spend one idle run per stalled release on an expiring western service day.

    The normal archive and any ready successors always go first. Use
    current checksums and the normal registry requirement, never a
    single UTC file or an inferred flight based on a timetable.
    """
    reports = previous.get("reviews", {})
    if (not previous.get("day") or first > now.date() - timedelta(days=2)
            or any(r.get("waiting_for") == str(first) for r in reports.values())):
        return None, {}
    for age in range(RECEIPT_WINDOW, WINDOW, -1):
        day = now.date() - timedelta(days=age)
        label = str(day)
        if label >= previous["day"] or reports.get(label, {}).get("version", 0) >= VERSION:
            continue
        path = ROOT / "flights" / (label + ".json")
        if not path.is_file() or not (ROOT / "movements" / path.name).is_file():
            continue
        rows = read_rows(path.read_bytes(), label)
        if rows and _western_gaps(label, rows, now):
            chosen, releases = ready_pair(client, day, now, {}, True)
            if chosen:
                return chosen, releases
    return None, {}


def supplemental_pair(client, first, now, previous):
    """Use one otherwise idle run per missing release for a verified second pass."""
    reviews = previous.get("reviews", {})
    if not previous.get("day") or first > now.date() - timedelta(days=1 if now.hour >= 16 else 2):
        return None, {}
    if any(r.get("staging", {}).get("waiting_for") == str(first) for r in reviews.values()):
        return None, {}
    choices = []
    for age in range(1, WINDOW + 1):
        day = now.date() - timedelta(days=age)
        label = str(day)
        report = reviews.get(label, {})
        path = ROOT / "flights" / (label + ".json")
        if (label >= previous["day"] or report.get("version") != VERSION
                or "staging" in report or not path.is_file()):
            continue
        gaps = _western_gaps(label, read_rows(path.read_bytes(), label), now)
        if gaps:
            choices.append((len(gaps), day))
    if not choices:
        return None, {}
    _, day = max(choices)
    releases, indexes = {}, {}
    for utc in (day, day - timedelta(days=1)):
        release = _recommended(client, utc, indexes)
        if not release:
            return None, {}
        releases[utc] = release
    return day, releases


def daily(client, day, lookup, airports, aircraft=None, *, release=None, supplemental=False):
    path = _cache_path(day)
    if not supplemental and path.exists():
        return json.loads(path.read_bytes())
    try:
        root, tag, parts = release or _release(client, day)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404 and day == datetime.now(BJT).date() - timedelta(days=1):
            return None
        raise
    with tempfile.TemporaryFile() as stream:
        for name, checksum in parts:
            print("Downloading", name, flush=True)
            download_part(client, f"{root}/download/{tag}/{name}", checksum, stream)
        if stream.tell() < 1024 or stream.tell() % 512:
            raise InvalidArchivePart("Incomplete tar blocks")
        stream.seek(-1024, 2)
        if stream.read() != bytes(1024):
            raise InvalidArchivePart("Missing tar end marker")
        stream.seek(0)
        rows = read_archive(stream, lookup, airports, aircraft)
    if aircraft and not supplemental:
        CACHE.mkdir(exist_ok=True, parents=True)
        # This is an evidence cache, not a published snapshot. Preserve
        # conflicting aircraft so subsequent replays reject the same cases.
        write_snapshot(path, json.dumps(rows, ensure_ascii=False, separators=(",", ":")))
    print(day, len(rows), "airborne matches", flush=True)
    return rows


def merge(rows, candidates, day):
    # Refuse to choose between conflicting aircraft for the same segment.
    candidates = [r for r in candidates if r.get("capture_method") != TIMED]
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


def net_legs(before, after, airports):
    """Count fully identified directed legs. Physical rows include unassigned aircraft."""
    def measured(rows):
        legs = {(flight_identity(r["flight_no"]), r["origin"], r["destination"]): r for r in rows
                if r.get("source") != "demo" and r.get("status") != PENDING
                and r.get("origin") and r.get("destination") and r.get("actual_aircraft") in AIRCRAFT_TYPES}
        return dict(total=len(legs), domestic=sum(a in airports and b in airports for _, a, b in legs),
                    western=sum(a in western_feed.WEST and b in western_feed.WEST for _, a, b in legs),
                    regional=sum(r["actual_aircraft"] in REGIONAL_TYPES for r in legs.values()),
                    overseas=sum(a not in airports and b not in airports for _, a, b in legs))
    start, end = measured(before), measured(after)
    return {name: count - start[name] for name, count in end.items()}


def check_replay(before, after, label):
    """A retrospective pass may fill gaps but may not remove or reassign a known leg."""
    current = {leg_key(r, label): r for r in after
               if r.get("status") != PENDING and r.get("source") != "demo"}
    for old in deduplicate(before, label):
        key = leg_key(old, label)
        if (not key or old.get("status") == PENDING or old.get("source") == "demo"
                or old.get("actual_aircraft") in (None, "", "UNKNOWN")):
            continue
        new = current.get(key)
        if (not new or new.get("actual_aircraft") != old["actual_aircraft"]
                or old.get("registration") and normalize_registration(old["registration"])
                != normalize_registration(new.get("registration"))):
            raise ValueError("Archive review would discard an existing aircraft observation")


def recover(directory, day, before, candidates, index, airports, aircraft, now, review):
    """Retroactive passes preserve typed segments and keep raw time samples out of snapshots."""
    label = day.isoformat()
    # Resolve historic operator labels before checking occupied segments.
    before = deduplicate(before, label)
    extra, regular, fixes = [], [], []
    for r in candidates:
        method = r.get("capture_method")
        if method == TIMED:
            fixes.append(r)
        elif r["flight_date"] == label:
            (extra if method in archive_regional.METHODS else regular).append(r)
    after = before if review else merge(mark_unresolved(before, index), regular, label)
    if extra:
        adjacent = []
        for delta in (-1, 1):
            other = directory / ((day + timedelta(days=delta)).isoformat() + ".json")
            if other.exists():
                adjacent.extend(read_rows(other.read_bytes(), other.stem))
        after = archive_regional.append_verified(after, extra, label, adjacent)
    if fixes and (directory.parent / "movements" / (label + ".json")).is_file():
        # Also check the existing snapshot and its prior observations. An
        # alternative tail in the flight window disqualifies the match.
        events = western_feed.review_saved(directory, label, airports, tail_index(aircraft), now, fixes)
        known = {(flight_identity(r["flight_no"]), r["origin"]): r for r in after if r.get("origin")}
        eligible = []
        for event in events:
            old = known.get((flight_identity(event["flight_no"]), event["origin"]))
            if old and old.get("status") != PENDING and (
                    old.get("registration") or old.get("destination") != event["destination"]
                    or old.get("actual_aircraft") not in (None, "", "UNKNOWN", event["actual_aircraft"])):
                continue
            if event.get("registration") and event.get("radar_captured_at"):
                eligible.append(event)
        after = apply_evidence(after, eligible)
    after = sorted(deduplicate(after, label), key=lambda r: (r["flight_no"], r.get("origin", "")))
    if any(r.get("capture_method") == TIMED for r in after):
        raise ValueError("Unassigned archive sample escaped into flight records")
    if review:
        check_replay(before, after, label)
    return after


def main():
    dest = ROOT / "coverage.json"
    previous = json.loads(dest.read_bytes()) if dest.exists() else {}
    now = datetime.now(BJT)
    today = now.date()
    day, review = select_day(now, previous, ROOT / "flights")
    if not day:
        return
    ready = verified_ahead(previous, today, ROOT / "flights")
    first = day
    supplemental = older = False
    with httpx.Client(follow_redirects=True, timeout=30) as client:
        day, releases = ready_pair(client, first, now, ready, review)
        if not day and not review:
            day, releases = supplemental_pair(client, first, now, previous)
            supplemental = review = bool(day)
        if not day and not review:
            day, releases = older_receipt_pair(client, first, now, previous)
            older = review = bool(day)
    if not day:
        return
    label = day.isoformat()
    print("Review" if review else "Daily", label, flush=True)
    keep = {str(day), str(day - timedelta(days=1)), previous.get("day")}
    if not supplemental:
        for cached in CACHE.glob(f"v{VERSION}-legs-????-??-??.json"):
            if cached.stem[-10:] not in keep:
                cached.unlink()
    index = VrsBulkRouteIndex()
    if not asyncio.run(index.load(timeout=60)):
        raise RuntimeError("No route index")
    airports = mainland_airports(index.cache_dir / "airports.csv")
    tar = Tar1090AircraftIndex()
    if not asyncio.run(tar.load(timeout=60)):
        print("::warning::Aircraft registry unavailable. Retaining the original mainland archive pass.")
        if review or first != day:
            raise RuntimeError("Registry required for replay")
    with httpx.Client(follow_redirects=True, timeout=90) as client:
        candidates = []
        for utc in (day, day - timedelta(days=1)):
            rows = daily(client, utc, index.lookup, airports, tar.aircraft,
                         release=releases.get(utc), supplemental=supplemental)
            if rows is None:
                return
            candidates.extend(rows)
        ref = set()
        if not review or label == previous.get("day"):
            try:
                ref = hk_reference(client, label, airports)
            except (httpx.HTTPError, ValueError, KeyError):
                pass
    subprocess.run(["git", "pull", "--rebase", "origin", "main"], check=True)
    current = json.loads(dest.read_bytes()) if dest.exists() else {}
    if current != previous:
        print("Archive cursor changed, retry with current snapshots.")
        return
    path = ROOT / "flights" / (label + ".json")
    before = read_rows(path.read_bytes(), label) if path.exists() else []
    if review and not before:
        raise ValueError("Missing snapshot during archive review")
    after = recover(path.parent, day, before, candidates, index, airports, tar.aircraft, now, review)
    if first != day and not review:
        check_replay(before, after, label)
    baseline = deduplicate(before, label)
    stats = report(label, baseline, after, airports, ref)
    stats["leg_version"] = VERSION if tar.aircraft else 3
    stats["net_legs"] = net_legs(baseline, after, airports)
    stats["observed_terminals"] = sum(r.get("route_evidence") == "observed_terminals" for r in after)
    stats["observed_ground_pairs"] = sum(r.get("route_evidence") == "observed_ground_pair" for r in after)
    stats["resolved_unassigned"] = sum(bool(r.get("resolved_unassigned")) for r in after)
    for method in archive_regional.METHODS:
        stats[method] = sum(r.get("capture_method") == method for r in after)
    stats["traced_segments"] = sum(r.get("source") == "adsb_trace" for r in after)
    stats["added"] = len(after) - len(before)
    ready = verified_ahead(previous, today, path.parent)
    if supplemental:
        missing = _western_gaps(label, before, now)
        found = missing - _western_gaps(label, after, now)
        summary = dict(waiting_for=str(first), gaps=len(missing), identified=len(found),
                       net_legs=stats["net_legs"], tags=[v[1] for v in releases.values()])
        print("Secondary archive", label, summary, flush=True)
        # Keep production metrics and the stalled day unchanged, even for
        # a zero-yield review. The marker prevents another download loop.
        coverage = dict(previous, reviews=dict(previous["reviews"]))
        coverage["reviews"][label] = dict(previous["reviews"][label])
        coverage["reviews"][label]["staging"] = summary
    else:
        coverage = publish_report(previous, stats, review, today, ready)
        if older:
            coverage["reviews"][label]["waiting_for"] = str(first)
    if not supplemental or after != before:
        save_rows(path, after)
    write_snapshot(dest, json.dumps(coverage, indent=2) + "\n")
    print(stats)


def failure_notice(error):
    """Expose the failed stage in Actions without URLs, cookies or response bodies."""
    trace = error.__traceback__
    stage = "main"
    while trace:
        code = trace.tb_frame.f_code
        if Path(code.co_filename).name in {"archive_collect.py", "archive_regional.py", "archive_terminal.py",
                                           "archive_schedule.py", "western_feed.py", "flight_legs.py"}:
            stage = f"{Path(code.co_filename).name} {code.co_name} line {trace.tb_lineno}"
        trace = trace.tb_next
    kind = type(error).__name__
    if isinstance(error, httpx.HTTPStatusError):
        kind += f" HTTP {error.response.status_code}"
    elif isinstance(error, OSError) and error.errno:
        kind += f" errno {error.errno}"
    return f"::error title=Daily archive::{stage} ({kind}). No snapshot published."


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(failure_notice(error), flush=True)
        raise SystemExit(1) from None
