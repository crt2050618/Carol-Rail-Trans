"""Pluggable aviation data providers (free live ADS-B + extensible commercial slots)."""

from __future__ import annotations

import asyncio
import math
import time
from abc import ABC, abstractmethod
from contextlib import asynccontextmanager
from datetime import date
from email.utils import parsedate_to_datetime
from functools import lru_cache
from typing import Any

import httpx

from backend.aviation_ref import (
    airframe_correction,
    extract_airline_iata,
    flight_identity,
    flight_no_to_callsign,
    legacy_radar_number,
    get_aircraft_info,
    get_airline_info,
    normalize_aircraft_code,
    normalize_flight_no,
    normalize_registration,
)
from backend.config import load_settings

USER_AGENT = "AeroPattern/0.2 (Personal Aviation Enthusiast Tool)"

# Preserve the domestic designators. The scheduled cloud job combines the
# two smaller batches, which keeps a normal day at 3 * 144 type requests.
CHINA_FLEET_TYPE_BATCHES: list[list[str]] = [
    "A320 A20N A319 A19N A318 A321 A21N BCS1 BCS3 E170 E75L E75S E290 E295 E190 E195 E135 E145 E120 "
    "C909 AJ27 MA60 Y12 Y12F D228 D328 J328 L410 "
    "SU95 E45X E110 C402 C404 C408 P212 BN2P BN2T SW4 C212 JS31".split(),
    "B738 B38M B737 B739 B39M B37M B736 B735 B734 B733 B732 C919 CRJ1 CRJ9 CRJ2 CRJ7 CRJX "
    "AT43 AT45 AT46 AT72 AT75 AT76 DH8A DH8B DH8C DH8D DHC6 C208 PC12 B190 JS32 JS41 "
    "B712 DHC2 DH2T DHC3 DH3T A148 A158".split(),
    "A359 A35K A333 A332 A338 A339 A342 A343 A345 A346 B789 B788 B78X B77W B772 B773 B748 B744 A388".split(),
    "B77L B763 B752 B753 B762 B764 B74Y A306 A310 B461 B462 B463 RJ85 RJ1H RJ70 F50 F70 F100 SF34 SB20".split(),
]
CLOUD_FLEET_TYPE_BATCHES = [*CHINA_FLEET_TYPE_BATCHES[:2], CHINA_FLEET_TYPE_BATCHES[2] + CHINA_FLEET_TYPE_BATCHES[3]]


@lru_cache(maxsize=1)
def _through_callsigns(path, modified):
    """Small disk-cache guard for isolated watchlist/interactive lookups."""
    import csv
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as stream:
        rows = csv.reader(stream)
        header = next(rows)
        cs, route = header.index("Callsign"), header.index("AirportCodes")
        return frozenset(row[cs].strip().upper() for row in rows
                         if len(row) > max(cs, route) and row[route].count("-") > 1)


def _known_through(callsign):
    from backend.config import DATA_DIR
    path = DATA_DIR / "vrs_cache" / "routes.csv"
    try:
        return callsign in _through_callsigns(path, path.stat().st_mtime_ns)
    except (OSError, ValueError, StopIteration):
        return False


@lru_cache(maxsize=1)
def _airport_index(path, modified):
    """Share the on-disk coordinates with interactive lookups, with no extra network call."""
    import csv
    from backend.airport_reference import index_airport

    aliases, positions = {}, {}
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as stream:
        for row in csv.DictReader(stream):
            ic = (row.get("ICAO") or "").strip().upper()
            ia = (row.get("IATA") or "").strip().upper()
            if ic or ia:
                try:
                    index_airport(aliases, positions, ic, ia, float(row["Latitude"]),
                                  float(row["Longitude"]), float(row["AltitudeFeet"]))
                except (KeyError, TypeError, ValueError):
                    # Other feeds may omit geometry but still carry valid aliases.
                    if ic and ia:
                        aliases[ic] = ia
    return aliases, positions


def _live_route(ac, route):
    from backend.config import DATA_DIR
    from global_feed import verified_fallback
    if not ac or not route:
        return None
    if route.get("callsign") and flight_identity(route["callsign"]) != flight_identity(ac.get("callsign")):
        return None
    path = DATA_DIR / "vrs_cache" / "airports.csv"
    try:
        _, positions = _airport_index(path, path.stat().st_mtime_ns)
    except (OSError, ValueError):
        return None
    return verified_fallback(ac, route, positions) or None


class AdsbDbProvider:
    """Free static aircraft & callsign route lookup via api.adsbdb.com (no API key)."""

    BASE_URL = "https://api.adsbdb.com/v0"

    async def lookup_aircraft(self, reg_or_hex: str, timeout: float = 8.0) -> dict[str, Any] | None:
        key = (reg_or_hex or "").strip().upper()
        if not key:
            return None
        url = f"{self.BASE_URL}/aircraft/{key}"
        try:
            async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
                resp = await client.get(url)
                if resp.status_code != 200:
                    return None
                data = resp.json().get("response", {}).get("aircraft")
                if not isinstance(data, dict):
                    return None
                icao_type = normalize_aircraft_code(data.get("icao_type") or data.get("type"))
                ac_info = get_aircraft_info(icao_type)
                op_icao = (data.get("registered_owner_operator_flag_code") or "").upper()
                airline_info = get_airline_info(op_icao) if op_icao else {"iata": "", "name_zh": data.get("registered_owner") or ""}
                return {
                    "registration": normalize_registration(data.get("registration") or key),
                    "icao_hex": (data.get("mode_s") or "").upper(),
                    "aircraft_icao": icao_type or "UNKNOWN",
                    "aircraft_name": ac_info["name"] if icao_type else (data.get("type") or "未知机型"),
                    "manufacturer": data.get("manufacturer") or ac_info["manufacturer"],
                    "is_widebody": bool(ac_info["is_widebody"]),
                    "airline_iata": airline_info.get("iata", ""),
                    "airline_name": airline_info.get("name_zh") or data.get("registered_owner") or "",
                    "owner_raw": data.get("registered_owner") or "",
                    "photo_url": data.get("url_photo") or data.get("url_photo_thumbnail") or "",
                    "source": "adsbdb",
                }
        except Exception:
            return None

    async def lookup_callsign_route(self, callsign: str, timeout: float = 8.0) -> dict[str, Any] | None:
        cs = (callsign or "").strip().upper()
        if not cs:
            return None
        if await asyncio.to_thread(_known_through, cs):
            return None
        url = f"{self.BASE_URL}/callsign/{cs}"
        try:
            async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
                resp = await client.get(url)
                if resp.status_code != 200:
                    return None
                fr = resp.json().get("response", {}).get("flightroute")
                if not isinstance(fr, dict):
                    return None
                origin = fr.get("origin") or {}
                dest = fr.get("destination") or {}
                airline = fr.get("airline") or {}
                raw_iata = (fr.get("callsign_iata") or "").strip().upper()
                raw_icao = (fr.get("callsign_icao") or cs).strip().upper()
                # Guard against adsbdb returning pure-numeric strings like "200" or "9955" when IATA airline code is unknown
                chosen_fn = normalize_flight_no(raw_iata) if (raw_iata and not raw_iata.isdigit()) else normalize_flight_no(raw_icao)
                if flight_identity(cs) not in (flight_identity(raw_icao), flight_identity(chosen_fn)):
                    return None
                corrected = legacy_radar_number(chosen_fn, raw_icao, "adsbdb")
                if corrected:
                    chosen_fn = corrected
                    airline = {"iata": corrected[:2]}
                return {
                    "callsign": raw_icao,
                    "flight_no": chosen_fn,
                    "airline_iata": (airline.get("iata") or "").upper() or extract_airline_iata(chosen_fn),
                    "airline_name": get_airline_info(airline.get("iata") or airline.get("icao") or extract_airline_iata(chosen_fn))["name_zh"],
                    "origin": (origin.get("iata_code") or "").upper(),
                    "origin_name": origin.get("name") or "",
                    "destination": (dest.get("iata_code") or "").upper(),
                    "destination_name": dest.get("name") or "",
                    "source": "adsbdb",
                }
        except Exception:
            return None


_LAST_HTTP_DATE = 253402300799  # 9999-12-31 23:59:59 UTC


def _retry_delay(value: str) -> float:
    """Retry-After can be a duration or an absolute HTTP date."""
    if not value:
        return 0.0
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        try:
            until = parsedate_to_datetime(value)
            if until.tzinfo is None:
                return 0.0
            seconds = until.timestamp() - time.time()
        except (ValueError, TypeError, AttributeError, OverflowError, OSError):
            return 0.0
    return seconds if 0 < seconds <= _LAST_HTTP_DATE - time.time() else 0.0


class AdsbLolProvider:
    """Free community live ADS-B radar via api.adsb.lol + opendata.adsb.fi (v3) with dual-source merging."""

    BASE_URL = "https://api.adsb.lol/v2"
    FALLBACK_BASE_URL = "https://opendata.adsb.fi/api/v2"
    FI_V3_BASE_URL = "https://opendata.adsb.fi/api/v3"
    _lol_lock: asyncio.Lock | None = None
    _fi_lock: asyncio.Lock | None = None
    _lol_last_ts: float = 0.0
    _fi_last_ts: float = 0.0

    def __init__(self, *, cloud=False):
        self.cloud = cloud
        self._point_client: httpx.AsyncClient | None = None
        self.lol_requests = 0
        self.retry_at = 0
        self.fi_retry_at = 0
        self.fi_requests = 0

    @property
    def fi_paused(self) -> bool:
        return self.fi_retry_at > time.time()

    @classmethod
    def _get_lol_lock(cls) -> asyncio.Lock:
        if cls._lol_lock is None:
            cls._lol_lock = asyncio.Lock()
        return cls._lol_lock

    @classmethod
    def _get_fi_lock(cls) -> asyncio.Lock:
        if cls._fi_lock is None:
            cls._fi_lock = asyncio.Lock()
        return cls._fi_lock

    def _normalize_ac(self, ac: dict[str, Any], source_name: str = "adsb_lol") -> dict[str, Any]:
        callsign = (ac.get("flight") or "").strip().upper()
        reg = normalize_registration(ac.get("r"))
        ac_icao = normalize_aircraft_code(ac.get("t"))
        ac_info = get_aircraft_info(ac_icao)
        return {
            "hex": (ac.get("hex") or "").upper(),
            "registration": reg,
            "callsign": callsign,
            "flight_no": normalize_flight_no(callsign) if callsign else "",
            "aircraft_icao": ac_icao or "UNKNOWN",
            "aircraft_name": ac_info["name"],
            "is_widebody": bool(ac_info["is_widebody"]),
            "alt_baro": ac.get("alt_baro"),
            "ground_speed": ac.get("gs"),
            "lat": ac.get("lat"),
            "lon": ac.get("lon"),
            "track": ac.get("track"),
            "squawk": ac.get("squawk") or "",
            "desc": ac.get("desc") or "",
            "seen_sec": ac.get("seen"),
            "seen_pos": ac.get("seen_pos"),
            "position_type": ac.get("type"),
            "nic": ac.get("nic"),
            "source": source_name,
        }

    @classmethod
    @asynccontextmanager
    async def cloud_points(cls, state=None):
        """Share only the point-source backoff across passes and collector runs."""
        provider = cls(cloud=True)
        if state is not None:
            until = state.get("adsb_fi_retry_at")
            if type(until) in (int, float) and time.time() < until <= _LAST_HTTP_DATE:
                provider.fi_retry_at = until
        async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}) as client:
            provider._point_client = client
            try:
                yield provider
            finally:
                provider._point_client = None
                if state is not None:
                    state["adsb_fi_retry_at"] = provider.fi_retry_at if provider.fi_paused else 0
                    state["adsb_fi_requests"] = state.get("adsb_fi_requests", 0) + provider.fi_requests

    async def _fetch_json_list(
        self, url: str, timeout: float, source_name: str
    ) -> tuple[int, list[dict[str, Any]], float]:
        try:
            if source_name == "adsb_fi" and self._point_client is not None:
                resp = await self._point_client.get(url, timeout=timeout)
            else:
                async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
                    resp = await client.get(url)
            if resp.status_code != 200:
                return resp.status_code, [], _retry_delay(resp.headers.get("Retry-After", ""))
            payload = resp.json()
            items = payload.get("ac") or payload.get("aircraft") or []
            batch = [self._normalize_ac(x, source_name) for x in items if isinstance(x, dict)]
            if self.cloud and source_name in {"adsb_lol", "adsb_fi"}:
                # Clocks may use seconds or milliseconds. A fresh-looking
                # seen_pos from an old cached response is still a stale fix.
                stamp = payload.get("now")
                if isinstance(stamp, (int, float)) and stamp > 1e12:
                    stamp /= 1000
                if not isinstance(stamp, (int, float)) or not -15 <= time.time()-stamp <= 60:
                    stamp = None
                for item in batch:
                    item["snapshot_time"] = stamp
            return 200, batch, 0.0
        except Exception:
            return 0, [], 0.0

    async def _query_lol_paced(self, lol_endpoint: str, timeout: float = 10.0) -> tuple[int, list[dict[str, Any]]]:

        url = f"{self.BASE_URL}/{lol_endpoint}"
        async with self._get_lol_lock():
            if self.retry_at > time.time() or (self.cloud and self.lol_requests >= len(CLOUD_FLEET_TYPE_BATCHES)):
                return 429, []
            elapsed = time.monotonic() - self.__class__._lol_last_ts
            if elapsed < 1.5:
                await asyncio.sleep(1.5 - elapsed)
            self.__class__._lol_last_ts = time.monotonic()
            self.lol_requests += 1
            status, items, retry_after = await self._fetch_json_list(url, timeout=timeout, source_name="adsb_lol")
            if status == 429:
                if not math.isfinite(retry_after):
                    retry_after = 0
                if self.cloud or retry_after > 15:
                    self.retry_at = int(time.time() + max(retry_after, 60)) + 1
                    return status, []
                wait_s = min(max(retry_after, 3.0), 15.0)
                await asyncio.sleep(wait_s)
                self.__class__._lol_last_ts = time.monotonic()
                status, items, _ = await self._fetch_json_list(url, timeout=timeout, source_name="adsb_lol")
            return status, items

    async def _query_fi_paced(
        self,
        fi_endpoint: str,
        timeout: float = 10.0,
        base_url: str | None = None,
    ) -> tuple[int, list[dict[str, Any]]]:

        target_base = (base_url or self.FALLBACK_BASE_URL).rstrip("/")
        async with self._get_fi_lock():
            if self.fi_paused:
                return 429, []
            elapsed = time.monotonic() - self.__class__._fi_last_ts
            if elapsed < 1.15:
                await asyncio.sleep(1.15 - elapsed)
            for attempt in range(2):
                self.__class__._fi_last_ts = time.monotonic()
                self.fi_requests += 1
                status, items, retry_after = await self._fetch_json_list(
                    f"{target_base}/{fi_endpoint}", timeout=timeout, source_name="adsb_fi"
                )
                if status in (401, 403):
                    delay = max(1800, retry_after)
                elif status == 429 or (status == 503 and retry_after):
                    delay = max(2.5 if not attempt else 60, retry_after)
                else:
                    return status, items
                # A long pause must not outlive the collector's whole budget.
                # Keep the pause even if a short sleep is cancelled at the deadline.
                self.fi_retry_at = math.ceil(time.time() + delay)
                if delay > 10 or attempt:
                    return status, []
                await asyncio.sleep(delay)
                self.fi_retry_at = 0

    async def _get_list(
        self,
        lol_endpoint: str,
        fi_endpoint: str | None = None,
        timeout: float = 10.0,
        fi_base_url: str | None = None,
    ) -> list[dict[str, Any]]:
        status, items = await self._query_lol_paced(lol_endpoint, timeout=timeout)
        if status == 200:
            return items
        if fi_endpoint:
            fb_status, fb_items = await self._query_fi_paced(
                fi_endpoint, timeout=timeout, base_url=fi_base_url
            )
            if fb_status == 200:
                return fb_items
        return []

    async def lookup_by_types(self, type_codes: list[str], timeout: float = 12.0) -> list[dict[str, Any]]:
        """Query global airborne aircraft matching comma-separated ICAO type codes on adsb.lol."""
        clean = [str(c).strip().upper() for c in type_codes if str(c).strip()]
        if not clean:
            return []
        _, items = await self._query_lol_paced(f"type/{','.join(clean)}", timeout=timeout)
        return items

    async def lookup_china_fleet_by_types(self, timeout: float = 14.0) -> list[dict[str, Any]]:
        """Global type sweep shared by the mainland and overseas collectors."""
        merged: dict[str, dict[str, Any]] = {}
        for batch_types in CLOUD_FLEET_TYPE_BATCHES if self.cloud else CHINA_FLEET_TYPE_BATCHES:
            items = await self.lookup_by_types(batch_types, timeout=timeout)
            for item in items:
                key = item.get("hex") or item.get("callsign") or item.get("registration")
                if not key:
                    continue
                if key not in merged:
                    merged[key] = item
                else:
                    if not merged[key].get("callsign") and item.get("callsign"):
                        merged[key]["callsign"] = item["callsign"]
                        merged[key]["flight_no"] = item["flight_no"]
                    if not merged[key].get("registration") and item.get("registration"):
                        merged[key]["registration"] = item["registration"]
        return list(merged.values())

    async def lookup_by_point_fi_only(
        self,
        lat: float,
        lon: float,
        dist_nm: int = 250,
        timeout: float = 10.0,
    ) -> list[dict[str, Any]]:
        """Query opendata.adsb.fi v3 point endpoint directly without touching adsb.lol rate quota."""
        dist = max(10, min(250, int(dist_nm)))
        _, items = await self._query_fi_paced(
            f"lat/{lat}/lon/{lon}/dist/{dist}",
            timeout=timeout,
            base_url=self.FI_V3_BASE_URL,
        )
        return items

    async def lookup_by_registration(self, reg: str, timeout: float = 10.0) -> list[dict[str, Any]]:
        norm = normalize_registration(reg)
        if not norm:
            return []
        return await self._get_list(f"reg/{norm}", fi_endpoint=f"registration/{norm}", timeout=timeout)

    async def lookup_by_hex(self, hex_code: str, timeout: float = 10.0) -> list[dict[str, Any]]:
        h = (hex_code or "").strip().lower()
        if not h:
            return []
        return await self._get_list(f"hex/{h}", fi_endpoint=f"icao/{h}", timeout=timeout)

    async def lookup_by_callsign(self, callsign: str, timeout: float = 10.0) -> list[dict[str, Any]]:
        cs = (callsign or "").strip().upper()
        if not cs:
            return []
        return await self._get_list(f"callsign/{cs}", fi_endpoint=f"callsign/{cs}", timeout=timeout)

    async def lookup_by_point(
        self,
        lat: float,
        lon: float,
        dist_nm: int = 250,
        timeout: float = 10.0,
        dual_merge: bool = False,
    ) -> list[dict[str, Any]]:
        """Free regional ADS-B sweep around (lat, lon).

        When dual_merge=True, queries BOTH adsb.lol and opendata.adsb.fi in parallel (each independently paced)
        and merges unique aircraft so complementary volunteer receivers inside China maximize coverage.
        """
        dist = max(10, min(250, int(dist_nm)))
        lol_ep = f"point/{lat}/{lon}/{dist}"
        fi_ep = f"lat/{lat}/lon/{lon}/dist/{dist}"
        if not dual_merge:
            return await self._get_list(
                lol_ep, fi_endpoint=fi_ep, timeout=timeout, fi_base_url=self.FI_V3_BASE_URL
            )

        (_, lol_items), (_, fi_items) = await asyncio.gather(
            self._query_lol_paced(lol_ep, timeout=timeout),
            self._query_fi_paced(fi_ep, timeout=timeout, base_url=self.FI_V3_BASE_URL),
        )
        merged: dict[str, dict[str, Any]] = {}
        for item in lol_items + fi_items:
            key = item.get("callsign") or item.get("hex") or item.get("registration")
            if not key:
                continue
            if key not in merged:
                merged[key] = item
            else:
                # Fill missing registration or aircraft type from the other feed
                if not merged[key].get("registration") and item.get("registration"):
                    merged[key]["registration"] = item["registration"]
                if merged[key].get("aircraft_icao") in ("", "UNKNOWN") and item.get("aircraft_icao") not in ("", "UNKNOWN"):
                    merged[key]["aircraft_icao"] = item["aircraft_icao"]
                    merged[key]["aircraft_name"] = item["aircraft_name"]
                    merged[key]["is_widebody"] = item["is_widebody"]
        return list(merged.values())


class VrsBulkRouteIndex:
    """Standing itineraries are hints. Only a two-stop list represents a single leg."""

    ROUTES_URL = "https://vrs-standing-data.adsb.lol/routes.csv"
    AIRPORTS_URL = "https://vrs-standing-data.adsb.lol/airports.csv"

    def __init__(self, cache_dir: Any = None) -> None:
        from pathlib import Path
        from backend.config import DATA_DIR

        self.cache_dir = Path(cache_dir) if cache_dir else DATA_DIR / "vrs_cache"
        self.routes: dict[str, tuple[str, ...]] = {}
        self.positions: dict[str, tuple[float, float, float]] = {}
        self.icao_to_iata: dict[str, str] = {}

    async def load(self, max_age_hours: int = 24, timeout: float = 25.0) -> int:
        """Download (or reuse fresh local cache of) airports.csv + routes.csv and index into memory."""
        import csv
        import io

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        ap_file = self.cache_dir / "airports.csv"
        rt_file = self.cache_dir / "routes.csv"

        def _is_fresh(p: Any) -> bool:
            return p.exists() and p.stat().st_size > 1000 and (time.time() - p.stat().st_mtime) < max_age_hours * 3600

        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
            if not _is_fresh(ap_file):
                try:
                    ra = await client.get(self.AIRPORTS_URL)
                    if ra.status_code == 200 and len(ra.content) > 1000:
                        ap_file.write_bytes(ra.content)
                except Exception:
                    pass
            if not _is_fresh(rt_file):
                try:
                    rr = await client.get(self.ROUTES_URL)
                    if rr.status_code == 200 and len(rr.content) > 10000:
                        rt_file.write_bytes(rr.content)
                except Exception:
                    pass

        if ap_file.exists():
            try:
                aliases, positions = _airport_index(ap_file, ap_file.stat().st_mtime_ns)
                self.icao_to_iata.update(aliases)
                self.positions.update(positions)
            except Exception:
                pass

        if rt_file.exists():
            try:
                text = rt_file.read_bytes().decode("utf-8-sig", errors="replace")
                for row in csv.DictReader(io.StringIO(text)):
                    cs = (row.get("Callsign") or "").strip().upper()
                    codes = (row.get("AirportCodes") or "").strip().upper()
                    if cs and codes and "-" in codes:
                        # Do not filter an unknown stop out of the middle of a route.
                        parts = tuple(self.icao_to_iata.get(p, p) for p in codes.split("-"))
                        if any(len(p) not in (3, 4) or not p.isalnum() for p in parts):
                            parts = ()
                        if cs in self.routes and self.routes[cs] != parts:
                            parts = ()  # conflicting itineraries are ambiguous too
                        self.routes[cs] = parts
            except Exception:
                pass
        return len(self.routes)

    def itinerary(self, callsign: str) -> tuple[str, ...] | None:
        return self.routes.get((callsign or "").strip().upper())

    def ambiguous(self, callsign: str) -> bool:
        route = self.itinerary(callsign)
        return route is not None and (len(route) != 2 or route[0] == route[1])

    def lookup(self, callsign: str) -> tuple[str, str] | None:
        route = self.itinerary(callsign)
        if route and len(route) == 2 and route[0] != route[1]:
            return route
        return None


class Tar1090AircraftIndex:
    """Free 650k+ global ICAO24 -> (registration, aircraft_icao) index backed by tar1090-db."""

    DB_URL = "https://raw.githubusercontent.com/wiedehopf/tar1090-db/csv/aircraft.csv.gz"

    def __init__(self, cache_dir: Any = None) -> None:
        from pathlib import Path
        from backend.config import DATA_DIR

        self.cache_dir = Path(cache_dir) if cache_dir else DATA_DIR / "vrs_cache"
        self.aircraft: dict[str, tuple[str, str]] = {}

    async def load(self, max_age_hours: int = 168, timeout: float = 25.0) -> int:
        """Download (or reuse cached) tar1090 aircraft.csv.gz and index into memory."""
        import gzip

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        db_file = self.cache_dir / "tar1090_aircraft.csv.gz"

        def _is_fresh(p: Any) -> bool:
            return p.exists() and p.stat().st_size > 100_000 and (time.time() - p.stat().st_mtime) < max_age_hours * 3600

        if not _is_fresh(db_file):
            try:
                async with httpx.AsyncClient(
                    timeout=timeout, follow_redirects=True, headers={"User-Agent": USER_AGENT}
                ) as client:
                    resp = await client.get(self.DB_URL)
                    if resp.status_code == 200 and len(resp.content) > 100_000:
                        db_file.write_bytes(resp.content)
            except Exception:
                pass

        if not db_file.exists():
            return 0

        try:
            raw = gzip.decompress(db_file.read_bytes()).decode("utf-8", errors="replace")
            for line in raw.splitlines():
                if not line:
                    continue
                parts = line.split(";")
                if len(parts) < 3:
                    continue
                hx = parts[0].strip().upper()
                if not hx:
                    continue
                reg = normalize_registration(parts[1]) if parts[1].strip() else ""
                ac_type = normalize_aircraft_code(parts[2]) if parts[2].strip() else ""
                if reg or ac_type:
                    self.aircraft[hx] = (reg, ac_type)
        except Exception:
            return len(self.aircraft)
        return len(self.aircraft)

    def lookup(self, icao_hex: str) -> tuple[str, str] | None:
        return self.aircraft.get((icao_hex or "").strip().upper())

    def enrich_aircraft(self, ac: dict[str, Any]) -> dict[str, Any]:
        """Fill missing registration and UNKNOWN aircraft_icao using the local ICAO24 index."""
        hit = self.lookup(ac.get("hex", ""))
        if not hit:
            return ac
        reg, ac_type = hit
        if not ac.get("registration") and reg:
            ac["registration"] = reg
        reported = ac.get("aircraft_icao")
        if reported in ("", "UNKNOWN") and ac_type:
            reported = ac_type
        correction = airframe_correction(ac.get("registration"), ac.get("hex"), reported)
        if correction:
            reported, ac["model_url"] = correction
            ac["model_source"] = "airframe_reference"
        if reported and reported != ac.get("aircraft_icao"):
            ac_type = reported
            ac_info = get_aircraft_info(ac_type)
            ac["aircraft_icao"] = ac_type
            ac["aircraft_name"] = ac_info["name"]
            ac["is_widebody"] = bool(ac_info["is_widebody"])
        return ac


class OpenSkyChinaProvider:
    """Best-effort 3rd free ADS-B source via OpenSky Network China bounding box."""

    STATES_URL = "https://opensky-network.org/api/states/all"

    async def fetch_china_states(self, timeout: float = 8.0) -> list[dict[str, Any]]:
        try:
            async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
                resp = await client.get(
                    self.STATES_URL,
                    params={"lamin": 17.5, "lomin": 73.0, "lamax": 54.0, "lomax": 136.0},
                )
                if resp.status_code != 200:
                    return []
                states = resp.json().get("states") or []
        except Exception:
            return []

        out: list[dict[str, Any]] = []
        received = time.time()
        for s in states:
            if not isinstance(s, list) or len(s) < 10:
                continue
            hx = str(s[0] or "").strip().upper()
            callsign = str(s[1] or "").strip().upper()
            if not hx or not callsign:
                continue
            on_ground = bool(s[8]) if len(s) > 8 else False
            baro_m = s[7] if len(s) > 7 else None
            alt_ft = "ground" if on_ground else (round(baro_m * 3.28084) if isinstance(baro_m, (int, float)) else None)
            vel_ms = s[9] if len(s) > 9 else None
            gs_kt = round(vel_ms * 1.94384, 1) if isinstance(vel_ms, (int, float)) else None
            out.append({
                "hex": hx,
                "registration": "",
                "callsign": callsign,
                "flight_no": normalize_flight_no(callsign),
                "aircraft_icao": "UNKNOWN",
                "aircraft_name": "未知机型",
                "is_widebody": False,
                "alt_baro": alt_ft,
                "ground_speed": gs_kt,
                "lat": s[6] if len(s) > 6 else None,
                "lon": s[5] if len(s) > 5 else None,
                "track": s[10] if len(s) > 10 else None,
                "squawk": str(s[14] or "") if len(s) > 14 else "",
                "desc": "",
                "seen_sec": received - s[4] if isinstance(s[4], (int, float)) else None,
                "seen_pos": received - s[3] if isinstance(s[3], (int, float)) else None,
                "source": "opensky",
            })
        return out


class AirplanesLiveProvider:
    """Best-effort 4th free ADS-B source (api.airplanes.live) with instant circuit-breaker on 403/429."""

    BASE_URL = "https://api.airplanes.live/v2"
    CHINA_HUB_POINTS: list[tuple[float, float, int]] = [
        (40.0, 116.5, 250),   # PEK
        (31.2, 121.5, 250),   # PVG
        (22.8, 113.8, 250),   # CAN
        (30.6, 104.0, 250),   # CTU
        (25.08, 121.23, 250), # TPE
        (30.7, 114.2, 250),   # WUH
        (34.4, 108.9, 250),   # XIY
        (36.5, 120.4, 250),   # TAO
    ]

    async def sweep_china_hubs(self, timeout: float = 6.0) -> list[dict[str, Any]]:
        helper = AdsbLolProvider()
        merged: dict[str, dict[str, Any]] = {}
        try:
            async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
                for idx, (lat, lon, dist) in enumerate(self.CHINA_HUB_POINTS):
                    if idx > 0:
                        await asyncio.sleep(1.1)
                    resp = await client.get(f"{self.BASE_URL}/point/{lat}/{lon}/{dist}")
                    if resp.status_code in (403, 429) or resp.status_code != 200:
                        break
                    items = resp.json().get("ac") or []
                    for raw in items:
                        if not isinstance(raw, dict):
                            continue
                        ac = helper._normalize_ac(raw, source_name="airplanes_live")
                        key = ac.get("hex") or ac.get("callsign") or ac.get("registration")
                        if key and key not in merged:
                            merged[key] = ac
        except Exception:
            pass
        return list(merged.values())


class CompositeLiveRadarService:
    """Combines free adsb.lol live positions + adsbdb metadata into rich AvGeek lookups."""

    def __init__(self) -> None:
        self.adsb_lol = AdsbLolProvider()
        self.adsbdb = AdsbDbProvider()

    async def probe_flight(
        self, flight_no: str, callsign_override: str = "", timeout: float = 8.0
    ) -> dict[str, Any]:
        norm_flight = normalize_flight_no(flight_no)
        callsign = (callsign_override or flight_no_to_callsign(norm_flight)).upper()

        live_hits, route_info = await asyncio.gather(
            self.adsb_lol.lookup_by_callsign(callsign, timeout=timeout),
            self.adsbdb.lookup_callsign_route(callsign, timeout=timeout),
        )
        # Fallback: also try raw normalized flight number as callsign if different
        if not live_hits and norm_flight != callsign:
            live_hits = await self.adsb_lol.lookup_by_callsign(norm_flight, timeout=timeout)

        live_ac = live_hits[0] if live_hits else None
        aircraft_meta = None
        if live_ac and (live_ac.get("registration") or live_ac.get("hex")):
            aircraft_meta = await self.adsbdb.lookup_aircraft(
                live_ac.get("registration") or live_ac.get("hex"), timeout=timeout
            )

        record_candidate = None
        if live_ac:
            route_info = await asyncio.to_thread(_live_route, live_ac, route_info)
            ac_code = live_ac["aircraft_icao"]
            if ac_code == "UNKNOWN" and aircraft_meta:
                ac_code = aircraft_meta.get("aircraft_icao", "UNKNOWN")
            reg = live_ac.get("registration") or (aircraft_meta.get("registration", "") if aircraft_meta else "")
            airline_iata = (
                (route_info or {}).get("airline_iata")
                or extract_airline_iata(norm_flight)
            )
            record_candidate = {
                "flight_no": norm_flight,
                "callsign": live_ac.get("callsign") or callsign,
                "airline_iata": airline_iata,
                "flight_date": date.today().isoformat(),
                "origin": (route_info or {}).get("origin", ""),
                "destination": (route_info or {}).get("destination", ""),
                "actual_aircraft": ac_code,
                "registration": reg,
                "status": "active",
                "source": "adsb_lol",
                "confidence": 0.95,
                "notes": f"ADS-B 实时雷达捕获 (高度: {live_ac.get('alt_baro', '-')} ft, 地速: {live_ac.get('ground_speed', '-')} kt)",
            }

        return {
            "flight_no": norm_flight,
            "callsign": callsign,
            "is_airborne": live_ac is not None,
            "live": live_ac,
            "route": route_info,
            "aircraft_meta": aircraft_meta,
            "record_candidate": record_candidate,
        }

    async def probe_registration(
        self, registration: str, known_hex: str = "", timeout: float = 8.0
    ) -> dict[str, Any]:
        reg = normalize_registration(registration)
        meta_task = self.adsbdb.lookup_aircraft(reg, timeout=timeout)
        live_task = self.adsb_lol.lookup_by_registration(reg, timeout=timeout)
        aircraft_meta, live_hits = await asyncio.gather(meta_task, live_task)

        hex_code = (known_hex or (aircraft_meta or {}).get("icao_hex") or "").upper()
        if not live_hits and hex_code:
            live_hits = await self.adsb_lol.lookup_by_hex(hex_code, timeout=timeout)

        live_ac = live_hits[0] if live_hits else None
        route_info = None
        if live_ac and live_ac.get("callsign"):
            route_info = await self.adsbdb.lookup_callsign_route(live_ac["callsign"], timeout=timeout)
            route_info = await asyncio.to_thread(_live_route, live_ac, route_info)

        record_candidate = None
        if live_ac and live_ac.get("callsign"):
            flight_no = (route_info or {}).get("flight_no") or normalize_flight_no(live_ac["callsign"])
            ac_code = live_ac.get("aircraft_icao")
            if (not ac_code or ac_code == "UNKNOWN") and aircraft_meta:
                ac_code = aircraft_meta.get("aircraft_icao", "UNKNOWN")
            record_candidate = {
                "flight_no": flight_no,
                "callsign": live_ac["callsign"],
                "airline_iata": (route_info or {}).get("airline_iata")
                or (aircraft_meta or {}).get("airline_iata")
                or extract_airline_iata(flight_no),
                "flight_date": date.today().isoformat(),
                "origin": (route_info or {}).get("origin", ""),
                "destination": (route_info or {}).get("destination", ""),
                "actual_aircraft": ac_code or "UNKNOWN",
                "registration": reg,
                "status": "active",
                "source": "adsb_lol",
                "confidence": 0.95,
                "notes": f"按机号实时雷达捕获 ({live_ac['callsign']})",
            }

        return {
            "registration": reg,
            "is_airborne": live_ac is not None,
            "live": live_ac,
            "route": route_info,
            "aircraft_meta": aircraft_meta,
            "record_candidate": record_candidate,
        }


# --- Extensible Commercial Aviation API Adapter Interfaces (Future Upgrade Slots) ---


class BaseCommercialHistoryProvider(ABC):
    """Contract for future paid historical providers (VariFlight, AeroDataBox, FR24 API)."""

    provider_id: str = ""
    display_name: str = ""

    @abstractmethod
    def is_configured(self) -> bool:
        ...

    @abstractmethod
    async def fetch_flight_history(self, flight_no: str, days: int = 30) -> list[dict[str, Any]]:
        ...


class VariFlightStubProvider(BaseCommercialHistoryProvider):
    provider_id = "variflight"
    display_name = "飞常准开放平台 (国内航班权威 · 预留插槽)"

    def is_configured(self) -> bool:
        return bool(load_settings()["aviation_apis"].get("variflight_api_key"))

    async def fetch_flight_history(self, flight_no: str, days: int = 30) -> list[dict[str, Any]]:
        raise NotImplementedError("预留插槽：填入飞常准商业 API Key 后可在此对接对应版本接口。")


class AeroDataBoxStubProvider(BaseCommercialHistoryProvider):
    provider_id = "aerodatabox"
    display_name = "AeroDataBox (国际航班高性价比 · 预留插槽)"

    def is_configured(self) -> bool:
        return bool(load_settings()["aviation_apis"].get("aerodatabox_api_key"))

    async def fetch_flight_history(self, flight_no: str, days: int = 30) -> list[dict[str, Any]]:
        raise NotImplementedError("预留插槽：填入 AeroDataBox RapidAPI Key 后可在此对接。")


class Fr24StubProvider(BaseCommercialHistoryProvider):
    provider_id = "fr24"
    display_name = "Flightradar24 官方 API (全球覆盖 · 预留插槽)"

    def is_configured(self) -> bool:
        return bool(load_settings()["aviation_apis"].get("fr24_api_token"))

    async def fetch_flight_history(self, flight_no: str, days: int = 30) -> list[dict[str, Any]]:
        raise NotImplementedError("预留插槽：填入 FR24 API Token 后可在此对接。")


def get_provider_status_list() -> list[dict[str, Any]]:
    cfg = load_settings()["aviation_apis"]
    return [
        {
            "id": "adsb_lol",
            "name": "adsb.lol 社区实时雷达",
            "type": "免费实时",
            "active": True,
            "needs_key": False,
            "note": "无需 Key，免费查询当前在飞航班/机号与机型",
        },
        {
            "id": "adsbdb",
            "name": "adsbdb 机队与航线字典",
            "type": "免费元数据",
            "active": True,
            "needs_key": False,
            "note": "无需 Key，免费反查注册号档案与呼号起降机场",
        },
        {
            "id": "variflight",
            "name": "飞常准开放平台 (预留)",
            "type": "商业历史",
            "active": bool(cfg.get("variflight_api_key")),
            "needs_key": True,
            "note": "适合未来升级国内航班全量历史与计划机型",
        },
        {
            "id": "aerodatabox",
            "name": "AeroDataBox (预留)",
            "type": "商业历史",
            "active": bool(cfg.get("aerodatabox_api_key")),
            "needs_key": True,
            "note": "适合未来升级国际航班近期历史拉取",
        },
        {
            "id": "fr24",
            "name": "Flightradar24 API (预留)",
            "type": "商业历史",
            "active": bool(cfg.get("fr24_api_token")),
            "needs_key": True,
            "note": "适合未来升级全球全量历史执飞数据",
        },
    ]
