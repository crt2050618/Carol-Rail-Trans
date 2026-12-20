"""Account registration, login, logout, and shared API key vault endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from backend.config import get_public_settings
from backend.services.auth_service import (
    get_auth_status,
    login_account,
    logout_account,
    pull_vault_to_local,
    push_local_ai_keys_to_vault,
    register_account,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class AuthCredentials(BaseModel):
    username: str
    password: str


@router.get("/status")
def api_auth_status() -> dict[str, Any]:
    return get_auth_status()


@router.post("/register")
async def api_auth_register(body: AuthCredentials) -> dict[str, Any]:
    res = await register_account(body.username, body.password)
    if res.get("ok"):
        res["settings"] = get_public_settings()
    return res


@router.post("/login")
async def api_auth_login(body: AuthCredentials) -> dict[str, Any]:
    res = await login_account(body.username, body.password)
    if res.get("ok"):
        res["settings"] = get_public_settings()
    return res


@router.post("/logout")
def api_auth_logout() -> dict[str, Any]:
    return logout_account()


@router.post("/sync-vault")
async def api_sync_vault() -> dict[str, Any]:
    pull_res = await pull_vault_to_local()
    if not pull_res.get("ok"):
        return pull_res
    await push_local_ai_keys_to_vault()
    return {**pull_res, "settings": get_public_settings()}
