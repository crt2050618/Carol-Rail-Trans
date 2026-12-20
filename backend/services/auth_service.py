"""Account authentication & shared AI API key vault service.

Supports:
1. Cloud Mode (Cloudflare Workers + D1 configured in cloud_data/auth_config.json):
   PC & Phone share the exact same account, unique username, PBKDF2 password, and AES-256-GCM encrypted API keys.
2. Local Fallback Mode (when auth_api_base is empty):
   Uses local SQLite `local_users` table with the identical validation & PBKDF2 hashing rules so users can test immediately.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
from pathlib import Path
from typing import Any

import httpx

from backend.config import BASE_DIR, load_settings, save_settings
from backend.database import DB_PATH, get_conn, now_iso

AUTH_CONFIG_PATH = BASE_DIR / "cloud_data" / "auth_config.json"
PASSWORD_RE = re.compile(r"^(?=.*[A-Za-z])(?=.*\d).{8,15}$")


def get_auth_api_base() -> str:
    if AUTH_CONFIG_PATH.exists():
        try:
            cfg = json.loads(AUTH_CONFIG_PATH.read_text(encoding="utf-8"))
            url = (cfg.get("auth_api_base") or "").strip().rstrip("/")
            if url:
                return url
        except Exception:
            pass
    return (load_settings().get("auth", {}).get("auth_api_base") or "").strip().rstrip("/")


def validate_username_password(username: str, password: str) -> str | None:
    u = (username or "").strip()
    if not u or len(u) > 32:
        return "用户名长度需为 1–32 个字符（中英文/数字均可）"
    if not PASSWORD_RE.match(password or ""):
        return "密码必须为 8–15 位，且至少包含 1 个英文字母和 1 个数字"
    return None


def _hash_password_local(password: str, salt: bytes) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000, dklen=32)
    return base64.b64encode(dk).decode("ascii")


def _get_saved_session() -> dict[str, Any]:
    return load_settings().get("auth_session", {}) or {}


def _save_session(session: dict[str, Any]) -> None:
    save_settings({"auth_session": session})


def _apply_vault_to_local_ai_settings(vault: dict[str, Any]) -> None:
    """Sync decrypted shared cloud API keys into local data/settings.json for seamless PC use."""
    if not isinstance(vault, dict):
        return
    ai_patch: dict[str, Any] = {}
    if vault.get("active_provider"):
        ai_patch["active_provider"] = vault["active_provider"]
    if "enable_fallback" in vault:
        ai_patch["enable_fallback"] = bool(vault["enable_fallback"])
    providers = vault.get("providers")
    if isinstance(providers, dict):
        p_patch: dict[str, Any] = {}
        for pid in ("deepseek", "qwen", "gemini"):
            if pid in providers and isinstance(providers[pid], dict):
                p = providers[pid]
                p_patch[pid] = {
                    "api_key": (p.get("api_key") or "").strip(),
                    "base_url": (p.get("base_url") or "").strip() or load_settings()["ai"]["providers"][pid]["base_url"],
                    "model": (p.get("model") or "").strip() or load_settings()["ai"]["providers"][pid]["model"],
                }
        if p_patch:
            ai_patch["providers"] = p_patch
    if ai_patch:
        save_settings({"ai": ai_patch})


def get_auth_status(db_path: Path = DB_PATH) -> dict[str, Any]:
    api_base = get_auth_api_base()
    sess = _get_saved_session()
    logged_in = bool(sess.get("username") and sess.get("token"))
    return {
        "mode": "cloud" if api_base else "local",
        "auth_api_base": api_base,
        "logged_in": logged_in,
        "user": {"id": sess.get("user_id"), "username": sess.get("username")} if logged_in else None,
    }


async def register_account(username: str, password: str, db_path: Path = DB_PATH) -> dict[str, Any]:
    err = validate_username_password(username, password)
    if err:
        return {"ok": False, "error": err}

    u = username.strip()
    api_base = get_auth_api_base()

    if api_base:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                r = await client.post(
                    f"{api_base}/api/auth/register",
                    json={"username": u, "password": password},
                )
                data = r.json()
                if not r.is_success or not data.get("ok"):
                    return {"ok": False, "error": data.get("error") or f"注册失败 (HTTP {r.status_code})"}
                _save_session({
                    "mode": "cloud",
                    "token": data["token"],
                    "username": data["user"]["username"],
                    "user_id": data["user"]["id"],
                })
                # Push any existing local AI keys into the brand-new cloud account automatically
                await push_local_ai_keys_to_vault(db_path=db_path)
                return {"ok": True, "mode": "cloud", "user": data["user"], "vault": data.get("vault")}
        except Exception as exc:
            return {"ok": False, "error": f"连接云端账号服务失败：{exc}"}

    # Local fallback mode
    lower = u.lower()
    salt = os.urandom(16)
    pw_hash = _hash_password_local(password, salt)
    now = now_iso()
    current_ai = load_settings()["ai"]
    vault_obj = {
        "active_provider": current_ai["active_provider"],
        "enable_fallback": current_ai["enable_fallback"],
        "providers": {
            pid: {
                "api_key": current_ai["providers"][pid].get("api_key", ""),
                "base_url": current_ai["providers"][pid].get("base_url", ""),
                "model": current_ai["providers"][pid].get("model", ""),
            }
            for pid in ("deepseek", "qwen", "gemini")
        },
    }

    with get_conn(db_path) as conn:
        exists = conn.execute("SELECT id FROM local_users WHERE username_lower = ?", (lower,)).fetchone()
        if exists:
            return {"ok": False, "error": "该用户名已被占用，请换一个名称"}
        cur = conn.execute(
            """
            INSERT INTO local_users (username, username_lower, password_salt, password_hash, vault_json, created_at, last_login_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (u, lower, base64.b64encode(salt).decode("ascii"), pw_hash, json.dumps(vault_obj, ensure_ascii=False), now, now),
        )
        uid = cur.lastrowid

    _save_session({"mode": "local", "token": f"local-{uid}", "username": u, "user_id": uid})
    return {"ok": True, "mode": "local", "user": {"id": uid, "username": u}}


async def login_account(username: str, password: str, db_path: Path = DB_PATH) -> dict[str, Any]:
    u = (username or "").strip()
    if not u or not password:
        return {"ok": False, "error": "请输入用户名和密码"}

    api_base = get_auth_api_base()
    if api_base:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                r = await client.post(
                    f"{api_base}/api/auth/login",
                    json={"username": u, "password": password},
                )
                data = r.json()
                if not r.is_success or not data.get("ok"):
                    return {"ok": False, "error": data.get("error") or f"登录失败 (HTTP {r.status_code})"}
                token = data["token"]
                _save_session({
                    "mode": "cloud",
                    "token": token,
                    "username": data["user"]["username"],
                    "user_id": data["user"]["id"],
                })
                # Pull decrypted shared keys into PC local settings immediately
                rm = await client.get(
                    f"{api_base}/api/auth/me?include_secrets=1",
                    headers={"Authorization": f"Bearer {token}"},
                )
                if rm.is_success and rm.json().get("ok"):
                    _apply_vault_to_local_ai_settings(rm.json().get("vault", {}))
                return {"ok": True, "mode": "cloud", "user": data["user"], "vault": data.get("vault")}
        except Exception as exc:
            return {"ok": False, "error": f"连接云端账号服务失败：{exc}"}

    # Local fallback mode
    with get_conn(db_path) as conn:
        row = conn.execute(
            "SELECT id, username, password_salt, password_hash, vault_json FROM local_users WHERE username_lower = ?",
            (u.lower(),),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "用户名或密码错误"}
        computed = _hash_password_local(password, base64.b64decode(row["password_salt"]))
        if not hmac.compare_digest(computed, row["password_hash"]):
            return {"ok": False, "error": "用户名或密码错误"}
        conn.execute("UPDATE local_users SET last_login_at = ? WHERE id = ?", (now_iso(), row["id"]))

    _save_session({"mode": "local", "token": f"local-{row['id']}", "username": row["username"], "user_id": row["id"]})
    try:
        _apply_vault_to_local_ai_settings(json.loads(row["vault_json"] or "{}"))
    except Exception:
        pass
    return {"ok": True, "mode": "local", "user": {"id": row["id"], "username": row["username"]}}


def logout_account() -> dict[str, Any]:
    _save_session({"mode": "", "token": "", "username": "", "user_id": None})
    return {"ok": True}


async def push_local_ai_keys_to_vault(db_path: Path = DB_PATH) -> dict[str, Any]:
    """Push current local AI settings into the logged-in user's shared vault (Cloudflare D1 or local SQLite)."""
    sess = _get_saved_session()
    if not sess.get("token") or not sess.get("username"):
        return {"ok": False, "skipped": True, "reason": "not_logged_in"}

    ai = load_settings()["ai"]
    vault_payload = {
        "active_provider": ai["active_provider"],
        "enable_fallback": ai["enable_fallback"],
        "providers": {
            pid: {
                "api_key": ai["providers"][pid].get("api_key", ""),
                "base_url": ai["providers"][pid].get("base_url", ""),
                "model": ai["providers"][pid].get("model", ""),
            }
            for pid in ("deepseek", "qwen", "gemini")
        },
    }

    api_base = get_auth_api_base()
    if api_base and sess.get("mode") == "cloud":
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                r = await client.put(
                    f"{api_base}/api/vault",
                    headers={"Authorization": f"Bearer {sess['token']}"},
                    json=vault_payload,
                )
                return {"ok": r.is_success, "mode": "cloud", "status": r.status_code}
        except Exception as exc:
            return {"ok": False, "mode": "cloud", "error": str(exc)}

    if sess.get("user_id"):
        with get_conn(db_path) as conn:
            conn.execute(
                "UPDATE local_users SET vault_json = ? WHERE id = ?",
                (json.dumps(vault_payload, ensure_ascii=False), sess["user_id"]),
            )
        return {"ok": True, "mode": "local"}
    return {"ok": False, "skipped": True}


async def pull_vault_to_local(db_path: Path = DB_PATH) -> dict[str, Any]:
    """Pull shared AI keys from Cloudflare D1 into local PC settings."""
    sess = _get_saved_session()
    api_base = get_auth_api_base()
    if not sess.get("token"):
        return {"ok": False, "error": "尚未登录账号"}
    if not api_base or sess.get("mode") != "cloud":
        return {"ok": True, "mode": "local", "message": "当前为本机预览账号模式，部署 Cloudflare Worker 后可自动跨设备同步。"}
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.get(
                f"{api_base}/api/auth/me?include_secrets=1",
                headers={"Authorization": f"Bearer {sess['token']}"},
            )
            data = r.json()
            if not r.is_success or not data.get("ok"):
                return {"ok": False, "error": data.get("error") or "拉取云端密钥失败"}
            _apply_vault_to_local_ai_settings(data.get("vault", {}))
            return {"ok": True, "mode": "cloud", "message": "已将云端账号共享的 API Key 同步到本机！"}
    except Exception as exc:
        return {"ok": False, "error": f"拉取失败：{exc}"}
