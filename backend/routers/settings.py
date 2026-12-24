"""Settings, data management, and reference metadata endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from backend.aviation_ref import AIRCRAFT_TYPES, AIRPORTS
from backend.config import get_public_settings, load_settings, save_settings
from backend.database import clear_demo_records, get_db_stats, prune_old_records
from backend.seed_data import seed_initial_data
from backend.services.auth_service import push_local_ai_keys_to_vault
from backend.services.providers import get_provider_status_list

router = APIRouter(prefix="/api", tags=["settings"])


class SettingsUpdateRequest(BaseModel):
    ai: dict[str, Any] | None = None
    aviation_apis: dict[str, Any] | None = None
    collector: dict[str, Any] | None = None
    ui: dict[str, Any] | None = None


@router.get("/settings")
def api_get_settings() -> dict[str, Any]:
    return {
        "settings": get_public_settings(),
        "stats": get_db_stats(),
        "providers": get_provider_status_list(),
        "aircraft_ref": {code: {"short": meta["short"], "series": meta.get("series", "")}
                         for code, meta in AIRCRAFT_TYPES.items()},
        "airports": [
            {"iata": code, "icao": val[0], "name": val[1], "city": val[2]}
            for code, val in AIRPORTS.items()
        ],
    }


@router.post("/settings")
async def api_update_settings(body: SettingsUpdateRequest) -> dict[str, Any]:
    current = load_settings()
    patch: dict[str, Any] = {}

    if body.ai is not None:
        ai_patch = dict(body.ai)
        # Preserve existing API keys when user leaves the password input blank
        if "providers" in ai_patch and isinstance(ai_patch["providers"], dict):
            cleaned_providers: dict[str, Any] = {}
            for pid, pval in ai_patch["providers"].items():
                if not isinstance(pval, dict):
                    continue
                p_copy = dict(pval)
                clear_flag = bool(p_copy.pop("clear_key", False))
                incoming_key = (p_copy.get("api_key") or "").strip()
                if clear_flag:
                    p_copy["api_key"] = ""
                elif not incoming_key:
                    p_copy.pop("api_key", None)
                else:
                    p_copy["api_key"] = incoming_key
                cleaned_providers[pid] = p_copy
            ai_patch["providers"] = cleaned_providers
        patch["ai"] = ai_patch

    if body.aviation_apis is not None:
        av_patch: dict[str, Any] = {}
        for k in ("variflight_api_key", "aerodatabox_api_key", "fr24_api_token"):
            if k in body.aviation_apis:
                val = (body.aviation_apis.get(k) or "").strip()
                if val:
                    av_patch[k] = val
                elif body.aviation_apis.get(f"{k}_clear"):
                    av_patch[k] = ""
        if av_patch:
            patch["aviation_apis"] = av_patch

    if body.collector is not None:
        patch["collector"] = body.collector

    if body.ui is not None:
        patch["ui"] = body.ui

    save_settings(patch)
    vault_sync = None
    if body.ai is not None:
        vault_sync = await push_local_ai_keys_to_vault()
    return {
        "ok": True,
        "settings": get_public_settings(),
        "providers": get_provider_status_list(),
        "stats": get_db_stats(),
        "vault_sync": vault_sync,
    }


@router.get("/data/stats")
def api_data_stats() -> dict[str, Any]:
    return get_db_stats()


@router.post("/data/clear-demo")
def api_clear_demo() -> dict[str, Any]:
    deleted = clear_demo_records()
    return {"ok": True, "deleted": deleted, "stats": get_db_stats()}


@router.post("/data/restore-demo")
def api_restore_demo() -> dict[str, Any]:
    res = seed_initial_data(force_demo_flights=True)
    return {"ok": True, **res, "stats": get_db_stats()}


@router.post("/data/prune-old")
def api_prune_old(days: int | None = None) -> dict[str, Any]:
    retention = days if days is not None else int(load_settings()["collector"].get("retention_days", 30))
    res = prune_old_records(retention_days=retention)
    return {"ok": True, **res, "stats": get_db_stats()}
