"""Pluggable aviation data providers (free live ADS-B + extensible commercial slots)."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from datetime import date
from typing import Any

import httpx

from backend.aviation_ref import (
    extract_airline_iata,
    flight_no_to_callsign,
    get_aircraft_info,
    get_airline_info,
    normalize_aircraft_code,
    normalize_flight_no,
    normalize_registration,
)
from backend.config import load_settings

USER_AGENT = "AeroPattern/0.1 (Personal Aviation Enthusiast Tool)"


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


class AdsbLolProvider:
    """Free community live ADS-B radar via api.adsb.lol + opendata.adsb.fi with dual-source merging."""

    BASE_URL = "https://api.adsb.lol/v2"
    FALLBACK_BASE_URL = "https://opendata.adsb.fi/api/v2"
    _lol_lock: asyncio.Lock | None = None
    _fi_lock: asyncio.Lock | None = None
    _lol_last_ts: float = 0.0
    _fi_last_ts: float = 0.0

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
            "source": source_name,
        }

    async def _fetch_json_list(self, url: str, timeout: float, source_name: str) -> tuple[int, list[dict[str, Any]]]:
        try:
            async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
                resp = await client.get(url)
                if resp.status_code != 200:
                    return resp.status_code, []
                payload = resp.json()
                items = payload.get("ac") or payload.get("aircraft") or []
                return 200, [self._normalize_ac(x, source_name) for x in items if isinstance(x, dict)]
        except Exception:
            return 0, []

    async def _query_lol_paced(self, lol_endpoint: str, timeout: float = 10.0) -> tuple[int, list[dict[str, Any]]]:
        import time

        async with self._get_lol_lock():
            elapsed = time.monotonic() - self.__class__._lol_last_ts
            if elapsed < 1.25:
                await asyncio.sleep(1.25 - elapsed)
            self.__class__._lol_last_ts = time.monotonic()
            return await self._fetch_json_list(
                f"{self.BASE_URL}/{lol_endpoint}", timeout=timeout, source_name="adsb_lol"
            )

    async def _query_fi_paced(self, fi_endpoint: str, timeout: float = 10.0) -> tuple[int, list[dict[str, Any]]]:
        import time

        async with self._get_fi_lock():
            elapsed = time.monotonic() - self.__class__._fi_last_ts
            if elapsed < 1.25:
                await asyncio.sleep(1.25 - elapsed)
            self.__class__._fi_last_ts = time.monotonic()
            return await self._fetch_json_list(
                f"{self.FALLBACK_BASE_URL}/{fi_endpoint}", timeout=timeout, source_name="adsb_lol"
            )

    async def _get_list(
        self,
        lol_endpoint: str,
        fi_endpoint: str | None = None,
        timeout: float = 10.0,
    ) -> list[dict[str, Any]]:
        status, items = await self._query_lol_paced(lol_endpoint, timeout=timeout)
        if status == 200:
            return items
        if fi_endpoint:
            fb_status, fb_items = await self._query_fi_paced(fi_endpoint, timeout=timeout)
            if fb_status == 200:
                return fb_items
        if status == 429:
            await asyncio.sleep(2.5)
            _, retry_items = await self._query_lol_paced(lol_endpoint, timeout=timeout)
            return retry_items
        return []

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
            return await self._get_list(lol_ep, fi_endpoint=fi_ep, timeout=timeout)

        (_, lol_items), (_, fi_items) = await asyncio.gather(
            self._query_lol_paced(lol_ep, timeout=timeout),
            self._query_fi_paced(fi_ep, timeout=timeout),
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
    """Free 630k+ global/Chinese callsign->(origin, dest) route resolver backed by vrs-standing-data.adsb.lol."""

    ROUTES_URL = "https://vrs-standing-data.adsb.lol/routes.csv"
    AIRPORTS_URL = "https://vrs-standing-data.adsb.lol/airports.csv"

    def __init__(self, cache_dir: Any = None) -> None:
        from pathlib import Path
        from backend.config import DATA_DIR

        self.cache_dir = Path(cache_dir) if cache_dir else DATA_DIR / "vrs_cache"
        self.routes: dict[str, tuple[str, str]] = {}
        self.icao_to_iata: dict[str, str] = {}

    async def load(self, max_age_hours: int = 24, timeout: float = 25.0) -> int:
        """Download (or reuse fresh local cache of) airports.csv + routes.csv and index into memory."""
        import csv
        import io
        import time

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
                text = ap_file.read_bytes().decode("utf-8-sig", errors="replace")
                for row in csv.DictReader(io.StringIO(text)):
                    ic = (row.get("ICAO") or "").strip().upper()
                    ia = (row.get("IATA") or "").strip().upper()
                    if ic and ia:
                        self.icao_to_iata[ic] = ia
            except Exception:
                pass

        if rt_file.exists():
            try:
                text = rt_file.read_bytes().decode("utf-8-sig", errors="replace")
                for row in csv.DictReader(io.StringIO(text)):
                    cs = (row.get("Callsign") or "").strip().upper()
                    codes = (row.get("AirportCodes") or "").strip().upper()
                    if cs and codes and "-" in codes:
                        parts = [p for p in codes.split("-") if len(p) in (3, 4)]
                        if len(parts) >= 2:
                            o = self.icao_to_iata.get(parts[0], parts[0])
                            d = self.icao_to_iata.get(parts[-1], parts[-1])
                            self.routes[cs] = (o, d)
            except Exception:
                pass
        return len(self.routes)

    def lookup(self, callsign: str) -> tuple[str, str] | None:
        return self.routes.get((callsign or "").strip().upper())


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
