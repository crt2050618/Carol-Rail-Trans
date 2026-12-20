"""Application configuration and local settings persistence."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
FRONTEND_DIR = BASE_DIR / "frontend"
DB_PATH = DATA_DIR / "aeropattern.db"
SETTINGS_PATH = DATA_DIR / "settings.json"
ENV_PATH = BASE_DIR / ".env"

DATA_DIR.mkdir(parents=True, exist_ok=True)


def _load_dotenv_into_environ() -> None:
    """Parse simple KEY=VALUE lines from .env if present (without external deps)."""
    if not ENV_PATH.exists():
        return
    try:
        for raw_line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ and value:
                os.environ[key] = value
    except OSError:
        pass


_load_dotenv_into_environ()


def default_settings() -> dict[str, Any]:
    return {
        "ai": {
            "active_provider": "deepseek",
            "enable_fallback": True,
            "fallback_order": ["deepseek", "qwen", "gemini"],
            "timeout_seconds": 45,
            "providers": {
                "deepseek": {
                    "label": "DeepSeek (主力 · 超低成本)",
                    "api_key": os.getenv("DEEPSEEK_API_KEY", ""),
                    "base_url": os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
                    "model": os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
                    "supports_vision": False,
                },
                "qwen": {
                    "label": "通义千问 Qwen (阿里云百炼 · 备用)",
                    "api_key": os.getenv("QWEN_API_KEY", ""),
                    "base_url": os.getenv(
                        "QWEN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
                    ),
                    "model": os.getenv("QWEN_MODEL", "qwen-plus"),
                    "supports_vision": False,
                },
                "gemini": {
                    "label": "Google Gemini (免费额度 · 支持识图导入)",
                    "api_key": os.getenv("GEMINI_API_KEY", ""),
                    "base_url": os.getenv(
                        "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta"
                    ),
                    "model": os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
                    "supports_vision": True,
                },
            },
        },
        "aviation_apis": {
            "variflight_api_key": os.getenv("VARIFLIGHT_API_KEY", ""),
            "aerodatabox_api_key": os.getenv("AERODATABOX_API_KEY", ""),
            "fr24_api_token": os.getenv("FR24_API_TOKEN", ""),
        },
        "collector": {
            "in_app_auto_collect": False,
            "interval_minutes": 30,
            "request_timeout_seconds": 10,
            "retention_days": 30,
            "enable_regional_sweep": True,
            "sweep_zones": [
                "cn_north",
                "cn_northwest",
                "cn_central",
                "cn_east",
                "cn_south",
                "cn_west",
                "cn_taiwan",
                "cn_northeast",
                "cn_farwest",
                "asia_hubs",
                "mideast_hubs",
                "europe_hubs",
                "americas_oceania",
            ],
        },
        "ui": {
            "include_demo_by_default": False,
            "default_days": 30,
        },
    }


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], val)
        else:
            result[key] = val
    return result


def load_settings() -> dict[str, Any]:
    cfg = default_settings()
    if SETTINGS_PATH.exists():
        try:
            saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                cfg = _deep_merge(cfg, saved)
        except (OSError, json.JSONDecodeError):
            pass
    return cfg


def save_settings(new_settings: dict[str, Any]) -> dict[str, Any]:
    current = load_settings()
    merged = _deep_merge(current, new_settings)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return merged


def mask_secret(secret: str) -> str:
    if not secret:
        return ""
    s = secret.strip()
    if len(s) <= 8:
        return "*" * len(s)
    return f"{s[:4]}{'*' * 8}{s[-4:]}"


def get_public_settings() -> dict[str, Any]:
    """Return settings safe for browser display (secrets masked)."""
    cfg = load_settings()
    pub = copy.deepcopy(cfg)
    pub.pop("auth_session", None)
    for p_cfg in pub["ai"]["providers"].values():
        raw_key = p_cfg.get("api_key", "")
        p_cfg["has_key"] = bool(raw_key and raw_key.strip())
        p_cfg["api_key_masked"] = mask_secret(raw_key)
        p_cfg["api_key"] = ""

    for k in list(pub["aviation_apis"].keys()):
        raw = pub["aviation_apis"][k]
        pub["aviation_apis"][f"{k}_has_value"] = bool(raw and raw.strip())
        pub["aviation_apis"][f"{k}_masked"] = mask_secret(raw)
        pub["aviation_apis"][k] = ""
    return pub
