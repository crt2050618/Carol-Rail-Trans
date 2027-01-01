"""Build the 0-cost mobile/desktop static website into `site/` for GitHub Pages.

Pure Python stdlib (zero external packages needed). Reads `cloud_data/flights/*.json`
and reference fleet/airport tables, producing a compact gzip-friendly `site/data/bundle.json`
plus mobile-first dual-theme PWA assets and vendored ECharts.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from backend.flight_legs import EVIDENCE, RADAR, visible_rows
from backend import cz_context, movement_history as history
from backend.flight_dedupe import client_records
import re
import shutil
import tempfile
from time import sleep
from collections import Counter, defaultdict
from backend.services.analytics import MIN_RATING_DAYS, percentage, recommendation_score, score_leg
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend.aviation_ref import (
    AIRCRAFT_TYPES, aircraft_display,
    AIRLINES,
    AIRPORTS,
    CN_AIRPORTS_PRIORITY,
    REGIONAL_TYPES,
    SHARED_OPERATORS,
    get_aircraft_info,
    get_airline_info,
    get_airport_info,
    normalize_flight_no,
    normalize_registration,
)
from backend.seed_data import FLEET_REFERENCE

BASE_DIR = Path(__file__).resolve().parent
CLOUD_DIR = BASE_DIR / "cloud_data"
FLIGHTS_DIR = CLOUD_DIR / "flights"
STATUS_PATH = CLOUD_DIR / "latest_status.json"
WATCHLIST_PATH = CLOUD_DIR / "watchlist.json"
PAGES_SRC = BASE_DIR / "pages_src"
FRONTEND_ECHARTS = BASE_DIR / "frontend" / "vendor" / "echarts.min.js"
OUT_DIR = BASE_DIR / "site"

BJT = timezone(timedelta(hours=8))


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _rename_snapshot(source: Path, target: Path) -> None:
    """A Windows scanner may briefly keep a newly built directory open."""
    delays = (0.05, 0.1, 0.2, 0.4, 0.8, 1.6)
    for attempt in range(len(delays) + 1):
        try:
            source.rename(target)
            return
        except OSError as exc:
            if (getattr(exc, "winerror", None) not in (5, 32, 33)
                    or attempt == len(delays) or target.exists()):
                raise
            sleep(delays[attempt])


def build_pages(out_dir: Path = OUT_DIR, flights_dir: Path = FLIGHTS_DIR) -> dict[str, Any]:
    out_dir = Path(out_dir).resolve()
    flights_dir = Path(flights_dir).resolve()
    for protected in (flights_dir, CLOUD_DIR, BASE_DIR / "data", PAGES_SRC, BASE_DIR / "frontend"):
        if protected.is_relative_to(out_dir) or out_dir.is_relative_to(protected):
            raise ValueError("Output and source directories must be separate")
    if out_dir.exists() and any(out_dir.iterdir()) and not (out_dir / ".nojekyll").is_file():
        raise ValueError("Refusing to replace an unrecognized directory")
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(dir=out_dir.parent, prefix=".aeropattern-"))
    previous = work / "previous"
    published = False
    try:
        stage = work / "new"
        stage.mkdir()
        result = _assemble_pages(stage, flights_dir)
        try:
            if out_dir.exists():
                _rename_snapshot(out_dir, previous)
            _rename_snapshot(stage, out_dir)
            published = True
        except BaseException:
            if previous.exists() and not out_dir.exists():
                try:
                    _rename_snapshot(previous, out_dir)
                except OSError as exc:
                    # Never clean up the only surviving copy of the last good site.
                    raise OSError(f"Unable to restore site. Previous snapshot saved at {previous}") from exc
            raise
        return dict(result, out_dir=str(out_dir))
    finally:
        if published or not previous.exists():
            shutil.rmtree(work)


def _daily_columns(records, sources):
    """Group like fields for HTTP compression. Only delta-code plain numeric suffixes."""
    columns = [[] for _ in range(8)]
    numbers, origins, destinations, models, tails, carriers, wide, provenance = columns
    previous = 0
    for i, (fn, _, origin, dest, model, tail, carrier, wb) in enumerate(records):
        suffix = fn.removeprefix(carrier)
        if suffix != fn and re.fullmatch("[1-9][0-9]{0,3}", suffix):
            current = int(suffix)
            numbers.append(current - previous)
            previous = current
        else:
            numbers.append(fn)  # Preserve leading zeros, operating suffixes and unknown carriers.
        origins.append(origin)
        destinations.append(dest)
        models.append(model)
        tails.append(tail)
        carriers.append(carrier)
        wide.append(wb)
        provenance.append(sources.get(i, ""))
    return columns


_NUMBER = re.compile(r"[A-Z0-9]{2}[A-Z]?([0-9]{1,5})[A-Z]?")


def _flight_group(fn):
    """Use the same bucket for IATA, ICAO and zero-padded spellings."""
    match = _NUMBER.fullmatch(fn)
    if match:
        return int(match[1]) % 256
    group = 0
    for char in fn:
        group = (group * 31 + ord(char)) % 256
    return group


def _flight_groups(directory, records, sources):
    """One independently verifiable history per number bucket, shared by all users."""
    groups = defaultdict(list)
    for i, row in enumerate(records):
        groups[_flight_group(row[0])].append(i)
    target = directory / "flights"
    target.mkdir()
    manifest = {}
    for group, indices in sorted(groups.items()):
        label = f"{group:02x}"
        entries = [records[i] + [sources.get(i, "")] for i in indices]
        raw = json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        (target / (label + ".json.gz")).write_bytes(gzip.compress(raw, compresslevel=4, mtime=0))
        manifest[label] = [len(entries), hashlib.sha256(raw).hexdigest()]
    return manifest


def _write_daily_updates(directory: Path, bundle: dict[str, Any]) -> None:
    """Publish replaceable whole days, including corrections and per-row provenance."""
    parts = directory / "days"
    parts.mkdir()
    index = {k: v for k, v in bundle.items() if k not in ("records", "leg_sources")}
    index["days"] = []
    records = bundle["records"]
    index["flight_groups"] = _flight_groups(directory, records, bundle["leg_sources"])
    start = 0
    while start < len(records):
        day = records[start][1]
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day) or (start and day <= records[start-1][1]):
            raise ValueError("Daily snapshots must be ordered by service date")
        end = start + 1
        while end < len(records) and records[end][1] == day:
            end += 1
        sources = {i-start: bundle["leg_sources"][i] for i in range(start, end)
                   if i in bundle["leg_sources"]}
        data = {"records": records[start:end], "leg_sources": sources}
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        (parts / f"{day}.json").write_bytes(raw)
        # Old clients and existing off-line caches keep using the exact same
        # row file and digest. The optional column form is transport only.
        columns = _daily_columns(data["records"], sources)
        (parts / f"{day}.cols.json").write_bytes(
            json.dumps(columns, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        index["days"].append({"day": day, "count": end-start, "sha256": hashlib.sha256(raw).hexdigest(),
                              "columns": 1})
        start = end
    (directory / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    _write_start_index(directory, index)


def _write_start_index(directory, index):
    """Make one flight usable without waiting for scores for every route.

    Ratings for the requested group and for the full snapshot are serialized
    from the same precomputed values. Older clients still use index.json.
    """
    start = dict(index)
    ratings = start.pop("ratings")
    groups = defaultdict(dict)
    for key, samples in ratings.items():
        group = _flight_group(key.partition("|")[0])
        groups[f"{group:02x}"][key] = samples
    folder = directory / "ratings"
    folder.mkdir()

    def write(path, values):
        raw = json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        path.write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()

    if not groups.keys() <= index["flight_groups"].keys():
        raise ValueError("Rating without a corresponding flight group")
    start["ratings_sha256"] = write(directory / "ratings.json", ratings)
    start["rating_groups"] = {label: write(folder / (label + ".json"), groups[label])
                              for label in index["flight_groups"]}
    write(directory / "start.json", start)


def _assemble_pages(out_dir: Path, flights_dir: Path) -> dict[str, Any]:

    # 1. Copy static PWA frontend assets
    if PAGES_SRC.exists():
        for item in PAGES_SRC.rglob("*"):
            if item.is_file():
                rel = item.relative_to(PAGES_SRC)
                dest = out_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, dest)

    shutil.copy2(BASE_DIR / "frontend/js/route-ranking.js", out_dir / "js/route-ranking.js")

    for asset in ("js/library.js", "css/library.css", "js/flight-view.js", "css/flight-view.css"):
        shutil.copy2(BASE_DIR / "frontend" / asset, out_dir / asset)
    shutil.copy2(CLOUD_DIR / "liveries.json", out_dir / "liveries.json")

    # Copy local ECharts so China mobile networks never fail on external CDN
    if FRONTEND_ECHARTS.exists():
        vendor_dir = out_dir / "vendor"
        vendor_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FRONTEND_ECHARTS, vendor_dir / "echarts.min.js")

    # Prevent GitHub Pages Jekyll from ignoring files
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    # 2. Gather real flights within retention_days (default 30)
    now_bjt = datetime.now(BJT)
    watch_cfg = _load_json(WATCHLIST_PATH, {})
    retention_days = int(watch_cfg.get("retention_days", 30))
    cutoff_str = (now_bjt.date() - timedelta(days=retention_days)).isoformat() if retention_days > 0 else ""

    daily_files = sorted(flights_dir.glob("*.json")) if flights_dir.exists() else []
    records_compact: list[list[Any]] = []
    leg_sources = {}
    samples = defaultdict(list)
    dates_included: list[str] = []
    unique_flights: set[str] = set()
    unique_routes: set[str] = set()
    unique_regs: set[str] = set()
    widebody_count = 0
    ac_counter: Counter[str] = Counter()
    awaiting, landing_times = defaultdict(list), defaultdict(list)
    completed_today = set()
    previous_completed = set()
    yesterday = str(now_bjt.date() - timedelta(days=1))
    observed_cz = set()
    movement_days = []

    for p in daily_files:
        if cutoff_str and re.match(r"^\d{4}-\d{2}-\d{2}$", p.stem) and p.stem < cutoff_str:
            continue
        rows = _load_json(p, None)
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError(f"Invalid snapshot {p.name}, refusing to publish partial data")
        dates_included.append(p.stem)
        typed = set()
        for r in visible_rows(client_records(rows, p.stem), p.stem):
            fn = (r.get("flight_no") or "").strip().upper()
            fdate = (r.get("flight_date") or p.stem).strip()[:10]
            if r.get("source") == "demo":
                continue
            ac = (r.get("actual_aircraft") or "").strip().upper()
            if not fn or not ac or fdate > now_bjt.date().isoformat() or fdate < cutoff_str:
                continue
            ori = (r.get("origin") or "").strip().upper()
            dst = (r.get("destination") or "").strip().upper()
            reg = normalize_registration(r.get("registration"))
            airline = (r.get("airline_iata") or fn[:2]).strip().upper()
            if re.fullmatch(r"CGZ\d+[A-Z]?", fn):
                fn, airline = normalize_flight_no(fn), "GY"
            info = get_aircraft_info(ac)
            if info["code"] in AIRCRAFT_TYPES:
                ac = info["code"]
            wb = int(info["is_widebody"])

            # Compact tuple: [flight_no, flight_date, origin, dest, aircraft, reg, airline_iata, is_widebody]
            if r.get("source") in EVIDENCE or (r.get("source") in RADAR and r.get("status") == "observed"):
                leg_sources[len(records_compact)] = r["source"]
            records_compact.append([fn, fdate, ori, dst, ac, reg, airline, wb])
            if fn.startswith("CZ") and fdate == str(now_bjt.date()):
                observed_cz.add((fn, ori))
            if ori and dst and ac != "UNKNOWN":
                if ac in AIRCRAFT_TYPES:
                    typed.add((fn, ori, dst))
                plan = r.get("scheduled_aircraft")
                samples[f"{fn}|{ori}|{dst}"].append({
                    "actual_aircraft": ac, "flight_date": fdate, "wb": wb, "reg": reg,
                    "scheduled_aircraft": get_aircraft_info(plan)["code"] if plan else "",
                })
            unique_flights.add(fn)
            if ori and dst:
                unique_routes.add(f"{ori}-{dst}")
            if reg:
                unique_regs.add(reg)
            if wb:
                widebody_count += 1
            ac_counter[ac] += 1
        try:
            checked, saved = history.read_day(flights_dir.parent / "movements", p.stem)
        except (OSError, ValueError):
            print(f"::warning::Skipping unreadable movement evidence for {p.stem}")
            continue
        arrivals = history.unambiguous(saved)
        if p.stem == str(now_bjt.date()):
            completed_today.update(row[:2] for row in saved)
        elif p.stem == yesterday:
            previous_completed.update(row[:2] for row in saved)
        for item in sorted(arrivals):
            group = landing_times if item[:3] in typed else awaiting
            group[item[0]].append(history.compact(p.stem, item))
        movement_days.append(history.summarize(p.stem, checked, arrivals, typed))

    for day, item, _ in history.connections(
            [flights_dir.parent / "movements"], cutoff_str, str(now_bjt.date())):
        awaiting[item[0]].append(history.compact(day, item[:6]))

    # 3. Build reference dictionaries (include ALL airports present in records via 6,415 global fallback!)
    airports_map = {code: {"name": val[1], "city": val[2]} for code, val in AIRPORTS.items()}
    for rec in records_compact:
        for ap_code in (rec[2], rec[3]):
            if ap_code and ap_code not in airports_map:
                info = get_airport_info(ap_code)
                airports_map[ap_code] = {"name": info["name_zh"], "city": info["city"]}
    airlines_map = {code: val[1] for code, val in AIRLINES.items()}
    for rec in records_compact:
        al_code = rec[6]
        if al_code and al_code not in airlines_map:
            airlines_map[al_code] = get_airline_info(al_code)["name_zh"]
    aircraft_ref = {
        code: {
            "name": meta["name"],
            **aircraft_display(code),
            "is_widebody": bool(meta["is_widebody"]),
            "regional": code in REGIONAL_TYPES,
            "tier": meta["tier"],
        }
        for code, meta in AIRCRAFT_TYPES.items()
    }
    fleet_map = {
        item["registration"]: {
            "registration": item["registration"],
            "aircraft_icao": item["aircraft_icao"],
            "aircraft_name": item["aircraft_name"],
            "airline_iata": item.get("airline_iata", ""),
            "airline_name": airlines_map.get(item.get("airline_iata", ""), item.get("airline_iata", "")),
            "cabin_layout": item.get("cabin_layout", ""),
            "has_wifi": bool(item.get("has_wifi")),
            "age_years": item.get("age_years"),
            "livery_name": item.get("livery_name", ""),
            "is_special_livery": bool(item.get("is_special_livery")),
            "notes": item.get("notes", ""),
        }
        for item in FLEET_REFERENCE
    }

    cloud_status = _load_json(STATUS_PATH, {})
    departures = history.departures(cloud_status, now_bjt, completed_today, previous_completed)
    cancellations = history.cancellations(cloud_status, now_bjt, completed_today | observed_cz, departures)
    # Checkpoints and untyped movements belong to the collector only.
    for feed in (cloud_status.get("movement_feed") or {}).values():
        for field in ("jobs", "leads", "regional_jobs", "gaps", "untyped", "deferred", "today_watch", "cz_codes"):
            feed.pop(field, None)
    auth_cfg = _load_json(CLOUD_DIR / "auth_config.json", {})
    # Score once per distinct sample, never ship a second scoring formula.
    # Each leg has at most one observation per day in the deduplicated snapshot.
    ratings = {}
    starts = [(now_bjt.date() - timedelta(days=n - 1)).isoformat() for n in (7, 14, 30)]
    for key, group in samples.items():
        if len(group) < MIN_RATING_DAYS:
            continue
        group.sort(key=lambda r: r["flight_date"], reverse=True)
        for start in starts:
            window = [r for r in group if r["flight_date"] >= start]
            if len(window) < MIN_RATING_DAYS or len(window) in ratings.get(key, {}):
                continue
            result = score_leg(window)
            if result["score"] is not None:
                rate = percentage(sum(row["wb"] for row in window), len(window))
                livery = any(fleet_map.get(row["reg"], {}).get("is_special_livery") for row in window)
                ratings.setdefault(key, {})[len(window)] = [
                    result["score"], result["grade"], recommendation_score(rate, result["score"], livery)
                ]
    bundle = {
        "ratings": ratings,
        "awaiting_aircraft": awaiting,
        "landing_times": landing_times,
        "board_departures": departures,
        "board_cancellations": cancellations,
        "cz_context": cz_context.context([flights_dir.parent], awaiting, str(now_bjt.date())),
        "movement_coverage": history.recent(movement_days, now_bjt.date()),
        "schema_version": 1,
        "generated_at_bjt": now_bjt.isoformat(timespec="seconds"),
        "retention_days": retention_days,
        "auth_api_base": (auth_cfg.get("auth_api_base") or "").strip().rstrip("/"),
        "cloud_status": cloud_status,
        "archive_coverage": _load_json(CLOUD_DIR / "coverage.json", {}),
        "stats": {
            "total_records": len(records_compact),
            "unique_flights": len(unique_flights),
            "unique_routes": len(unique_routes),
            "unique_registrations": len(unique_regs),
            "widebody_records": widebody_count,
            "days_stored": len(dates_included),
            "date_from": dates_included[0] if dates_included else "",
            "date_to": dates_included[-1] if dates_included else "",
            "top_aircraft": [{"code": k, "count": v} for k, v in ac_counter.most_common(12)],
        },
        "airports": airports_map,
        "priority_airports": sorted(CN_AIRPORTS_PRIORITY),
        "airlines": airlines_map,
        "airline_icao": {code: get_airline_info(code)["icao"] for code in airlines_map},
        "shared_operators": SHARED_OPERATORS,
        "aircraft_ref": aircraft_ref,
        "fleet": fleet_map,
        "records": records_compact,
        "leg_sources": leg_sources,
    }

    if not records_compact:
        raise ValueError("No observations available. Keep the previous deployment.")
    # Fingerprint the interface only. New data does not require installing a new worker.
    index = (out_dir / "index.html").read_text(encoding="utf-8")
    # Tie each script/style URL to its contents, including the shared files
    # copied from the desktop UI. Browser and worker must request the same URL.
    def asset_version(match):
        ref = match[2]
        revision = hashlib.sha256((out_dir / ref).read_bytes()).hexdigest()[:16]
        return f'{match[1]}"{ref}?v={revision}"'

    index = re.sub(r'((?:src|href)=)"(\./(?:js|css|vendor)/[\w./-]+\.(?:js|css))(?:\?v=[\w.-]+)?"',
                   asset_version, index)
    (out_dir / "index.html").write_text(index, encoding="utf-8")
    shell = ["./", "./index.html", "./icon-192.png", "./icon-512.png"]
    shell.extend(re.findall(r'(?:src|href)="(\./(?:css/|js/|vendor/|icon\.|manifest\.)[^"]+)"', index))
    shell = list(dict.fromkeys(shell))
    worker = out_dir / "sw.js"
    template = worker.read_text(encoding="utf-8").replace("/* SHELL */ []", json.dumps(shell))
    digest = hashlib.sha256(template.encode("utf-8"))
    for item in shell[1:]:
        digest.update((out_dir / item.split("?")[0]).read_bytes())
    worker.write_text(template.replace("SHELL_VERSION", digest.hexdigest()[:16]), encoding="utf-8")
    data_dir = out_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    _write_daily_updates(data_dir, bundle)
    (data_dir / "health.json").write_text(json.dumps({
        "daily_version": 1,
        "radar_health": cloud_status.get("radar_health", {}),
        "last_run_bjt": cloud_status.get("last_run_bjt"),
        "generated_at_bjt": bundle["generated_at_bjt"],
        "records": len(records_compact),
    }), encoding="utf-8")
    # Small public example for the download site, without a second full bundle.
    example = {r[1]: r[4] for r in records_compact if r[0] == "CA1519" and r[2:4] == ["PEK", "SHA"]}
    dates = [(now_bjt.date() - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    (data_dir / "preview.json").write_text(json.dumps({
        "flight": "CA1519", "days": [[d, example.get(d)] for d in dates],
    }), encoding="utf-8")
    bundle_path = data_dir / "bundle.json"
    bundle_path.write_text(
        json.dumps(bundle, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )

    size_kb = round(bundle_path.stat().st_size / 1024, 1)
    print(
        f"[AeroPattern Pages] Built static site | "
        f"records={len(records_compact)}, flights={len(unique_flights)}, "
        f"days={len(dates_included)}, bundle={size_kb} KB"
    )
    return {
        "out_dir": str(out_dir),
        "records": len(records_compact),
        "unique_flights": len(unique_flights),
        "days": len(dates_included),
        "bundle_kb": size_kb,
    }


if __name__ == "__main__":
    build_pages()
