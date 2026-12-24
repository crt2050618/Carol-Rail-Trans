"""Multi-model Aviation AI Agent supporting DeepSeek, Qwen (DashScope), and Google Gemini."""

from __future__ import annotations

import base64
import json
import re
import time
from typing import Any

import httpx

from backend.aviation_ref import (
    AIRCRAFT_ALIASES,
    AIRCRAFT_TYPES,
    AIRPORTS,
    normalize_aircraft_code,
    normalize_flight_no,
    normalize_registration,
)
from backend.config import load_settings
from backend.database import DB_PATH, get_conn, now_iso
from backend.services.analytics import (
    analyze_flight_pattern,
    analyze_registration,
    compare_route,
)

CITY_TO_AIRPORTS: dict[str, list[str]] = {
    "北京": ["PEK", "PKX"],
    "首都": ["PEK"],
    "大兴": ["PKX"],
    "上海": ["SHA", "PVG"],
    "虹桥": ["SHA"],
    "浦东": ["PVG"],
    "广州": ["CAN"],
    "深圳": ["SZX"],
    "成都": ["CTU", "TFU"],
    "双流": ["CTU"],
    "天府": ["TFU"],
    "重庆": ["CKG"],
    "昆明": ["KMG"],
    "西安": ["XIY"],
    "杭州": ["HGH"],
    "厦门": ["XMN"],
    "香港": ["HKG"],
    "新加坡": ["SIN"],
    "迪拜": ["DXB"],
    "法兰克福": ["FRA"],
}

SYSTEM_PROMPT_AVIATION = """你是 AeroPattern 的资深民航数据分析师与飞友顾问。
你的用户包括飞行爱好者（关心打卡特定宽体机/C919/747-8/A380/彩绘机、注册号轮换、客舱构型）以及普通旅客（关心宽体率、舒适度、防临时“大改小”换机）。

必须严格遵守以下规则：
1. 【绝对忠于真实统计数据】只基于提供的结构化统计数据作答，绝不编造未出现的执飞记录、注册号或百分比。
2. 【明确区分数据来源】如果统计数据里包含示例数据（demo_flights > 0），要在文末简短提醒用户该部分含内置演示数据，建议通过雷达蹲守或导入更新最新实飞记录。
3. 【专业且通俗】善用航空常识解释现象（例如：周一至周五公商务宽体、周末换小机；3月底/10月底民航换季运力调整；不同注册号的 1-2-1 反鱼骨 vs 2-2-2 客舱区别），给出可执行的购票/选座/打卡建议。
4. 有效日期不足 7 天或稳定度评分为空时，仅描述已采集样本，不推测未来班次或评级。稳定度不等于预测概率。提醒旅客临行前复查航司排班。
请使用结构清晰、易读的中文 Markdown 输出。"""


def _resolve_provider_order(requested_provider: str | None = None) -> list[tuple[str, dict[str, Any]]]:
    cfg = load_settings()["ai"]
    providers = cfg.get("providers", {})
    primary = requested_provider or cfg.get("active_provider", "deepseek")
    order = [primary]
    if cfg.get("enable_fallback", True):
        for p in cfg.get("fallback_order", ["deepseek", "qwen", "gemini"]):
            if p not in order:
                order.append(p)
        for p in providers:
            if p not in order:
                order.append(p)
    return [(pid, providers[pid]) for pid in order if pid in providers]


async def _call_openai_compatible(
    provider_cfg: dict[str, Any],
    messages: list[dict[str, str]],
    timeout: float = 45.0,
    temperature: float = 0.4,
    max_tokens: int = 1600,
) -> str:
    base_url = (provider_cfg.get("base_url") or "").rstrip("/")
    api_key = (provider_cfg.get("api_key") or "").strip()
    model = (provider_cfg.get("model") or "").strip()
    if not api_key:
        raise RuntimeError("未配置 API Key")

    url = f"{base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            detail = resp.text[:300]
            raise RuntimeError(f"HTTP {resp.status_code}: {detail}")
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("模型返回为空 choices")
        content = choices[0].get("message", {}).get("content", "")
        if not content:
            raise RuntimeError("模型返回内容为空")
        return content.strip()


async def _call_gemini_native(
    provider_cfg: dict[str, Any],
    messages: list[dict[str, str]],
    timeout: float = 45.0,
    temperature: float = 0.4,
    image_bytes: bytes | None = None,
    image_mime: str = "image/png",
) -> str:
    base_url = (provider_cfg.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    api_key = (provider_cfg.get("api_key") or "").strip()
    model = (provider_cfg.get("model") or "gemini-3.5-flash").strip()
    if not api_key:
        raise RuntimeError("未配置 Gemini API Key")

    url = f"{base_url}/models/{model}:generateContent"
    system_texts = [m["content"] for m in messages if m.get("role") == "system"]
    contents: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role")
        if role == "system":
            continue
        gemini_role = "model" if role == "assistant" else "user"
        parts: list[dict[str, Any]] = [{"text": m.get("content", "")}]
        contents.append({"role": gemini_role, "parts": parts})

    if image_bytes and contents:
        contents[-1]["parts"].append({
            "inlineData": {
                "mimeType": image_mime,
                "data": base64.b64encode(image_bytes).decode("ascii"),
            }
        })

    payload: dict[str, Any] = {
        "contents": contents,
        "generationConfig": {"temperature": temperature, "maxOutputTokens": 2048},
    }
    if system_texts:
        payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_texts)}]}

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, params={"key": api_key}, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError("Gemini 返回为空 candidates")
        parts = candidates[0].get("content", {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
        if not text:
            raise RuntimeError("Gemini 返回文本为空")
        return text


async def call_llm_with_fallback(
    messages: list[dict[str, str]],
    provider_override: str | None = None,
    temperature: float = 0.4,
) -> dict[str, Any]:
    cfg = load_settings()["ai"]
    timeout = float(cfg.get("timeout_seconds", 45))
    candidates = _resolve_provider_order(provider_override)
    configured = [(pid, pcfg) for pid, pcfg in candidates if (pcfg.get("api_key") or "").strip()]

    if not configured:
        return {
            "ok": False,
            "error": "尚未配置任何大模型 API Key。请前往「系统设置」填入 DeepSeek、通义千问或 Gemini 的 API Key（所有统计图表无需 Key 即可正常使用）。",
            "attempts": [],
        }

    attempts: list[dict[str, str]] = []
    for pid, pcfg in configured:
        t0 = time.perf_counter()
        try:
            if pid == "gemini":
                text = await _call_gemini_native(pcfg, messages, timeout=timeout, temperature=temperature)
            else:
                text = await _call_openai_compatible(pcfg, messages, timeout=timeout, temperature=temperature)
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            return {
                "ok": True,
                "provider": pid,
                "provider_label": pcfg.get("label", pid),
                "model": pcfg.get("model", ""),
                "latency_ms": elapsed_ms,
                "content": text,
                "attempts": attempts,
            }
        except Exception as exc:
            attempts.append({"provider": pid, "model": pcfg.get("model", ""), "error": str(exc)})

    err_summary = "；".join(f"{a['provider']} 失败({a['error'][:80]})" for a in attempts)
    return {
        "ok": False,
        "error": f"所有已配置模型均调用失败：{err_summary}",
        "attempts": attempts,
    }


async def test_provider_connection(provider_id: str) -> dict[str, Any]:
    cfg = load_settings()["ai"]
    pcfg = cfg.get("providers", {}).get(provider_id)
    if not pcfg:
        return {"ok": False, "provider": provider_id, "error": "未知的模型提供方"}
    if not (pcfg.get("api_key") or "").strip():
        return {"ok": False, "provider": provider_id, "error": "尚未保存该模型的 API Key，请先填写并保存设置"}

    t0 = time.perf_counter()
    ping_msgs = [{"role": "user", "content": "请只回复两个字母：OK"}]
    try:
        if provider_id == "gemini":
            reply = await _call_gemini_native(pcfg, ping_msgs, timeout=20.0, temperature=0.0)
        else:
            reply = await _call_openai_compatible(pcfg, ping_msgs, timeout=20.0, temperature=0.0, max_tokens=20)
        return {
            "ok": True,
            "provider": provider_id,
            "model": pcfg.get("model", ""),
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "reply": reply[:60],
        }
    except Exception as exc:
        return {
            "ok": False,
            "provider": provider_id,
            "model": pcfg.get("model", ""),
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "error": str(exc),
        }


async def analyze_flight_with_ai(
    flight_no: str,
    days: int = 60,
    include_demo: bool = True,
    provider_override: str | None = None,
    origin: str | None = None,
    destination: str | None = None,
) -> dict[str, Any]:
    stats = analyze_flight_pattern(flight_no, days=days, include_demo=include_demo, origin=origin, destination=destination)
    if not stats.get("found"):
        return {"ok": False, "error": stats.get("message", "暂无该航班数据，无法分析。")}

    compact_payload = {
        "flight_no": stats["flight_no"],
        "airline": stats["airline"],
        "origin": stats["origin"],
        "destination": stats["destination"],
        "date_range": stats["date_range"],
        "total_flights": stats["total_flights"],
        "real_flights": stats["real_flights"],
        "demo_flights": stats["demo_flights"],
        "dominant_aircraft": stats["dominant_aircraft"],
        "dominant_aircraft_name": stats["dominant_aircraft_name"],
        "dominant_ratio_pct": stats["dominant_ratio"],
        "widebody_rate_pct": stats["widebody_rate"],
        "swap_rate_pct": stats["swap_rate"],
        "stability_score": stats["stability_score"],
        "stability_grade": stats["stability_grade"],
        "sample_days": stats["sample_days"],
        "stability_label": stats["stability_label"],
        "current_streak": stats["current_streak"],
        "aircraft_distribution": stats["aircraft_distribution"],
        "weekday_matrix": stats["weekday_matrix"],
        "weekday_summary": stats["weekday_summary"],
        "change_point": stats["change_point"],
        "season_notice": stats["season_notice"],
        "registrations_top8": stats["registrations"][:8],
        "special_liveries": stats["special_liveries"],
        "recent_10_flights": [
            {
                "date": r["flight_date"],
                "sched": r["scheduled_aircraft"],
                "actual": r["actual_aircraft"],
                "reg": r["registration"],
                "source": r["source"],
            }
            for r in stats["records"][:10]
        ],
    }

    user_prompt = (
        f"请基于以下 {stats['flight_no']} 的真实确定性统计数据，生成一份面向飞友和旅客的《执飞规律与选座研判报告》。\n"
        "仅分析所选航段，少于7个有效日期不得评级或推算置信概率，未采集不代表停飞。\n"
        "请包含以下 4 个小节：\n"
        "1. **主要机型与样本量**（仅当样本足够时讨论趋势及局限）\n"
        "2. **周期与换型规律拆解**（星期分布特征、是否存在近期换型/换季拐点、换机风险评估）\n"
        "3. **机队注册号与彩绘/客舱亮点**（具体常飞机号、客舱硬件布局、Wi-Fi、机龄与彩绘偶遇概率）\n"
        "4. **飞友打卡 & 旅客购票建议**（哪几天最推荐买、起飞前多久需二次核对）\n\n"
        f"统计数据 JSON：\n```json\n{json.dumps(compact_payload, ensure_ascii=False, indent=2)}\n```"
    )

    result = await call_llm_with_fallback(
        [
            {"role": "system", "content": SYSTEM_PROMPT_AVIATION},
            {"role": "user", "content": user_prompt},
        ],
        provider_override=provider_override,
    )

    if result.get("ok"):
        with get_conn(DB_PATH) as conn:
            conn.execute(
                """
                INSERT INTO ai_reports (target_type, target_key, provider, model, content, created_at)
                VALUES ('flight', ?, ?, ?, ?, ?)
                """,
                (stats["flight_no"], result["provider"], result["model"], result["content"], now_iso()),
            )
    return result


async def analyze_route_with_ai(
    origin: str,
    destination: str,
    days: int = 60,
    bidirectional: bool = False,
    include_demo: bool = True,
    provider_override: str | None = None,
    same_city: bool = False,
) -> dict[str, Any]:
    comp = compare_route(origin, destination, days=days, bidirectional=bidirectional,
                         same_city=same_city, include_demo=include_demo)
    if comp["flight_count"] == 0:
        return {"ok": False, "error": f"本地数据库暂无 {origin}->{destination} 航线的执飞统计数据。"}

    user_prompt = (
        f"请基于以下航线 {comp['origin']['name_zh']}({comp['origin']['iata']}) → {comp['destination']['name_zh']}({comp['destination']['iata']}) "
        f"近 {days} 天的各航班执飞统计排行，给出专业且易懂的《航线宽体机与稳妥选班指南》：\n"
        "1. **宽体机执飞记录**（仅推荐已有评分的航段，无评分则不推荐）\n"
        "2. **飞友打卡彩绘/明星机推荐**（如 C919 / 747-8 / A380 / 彩绘机）\n"
        "3. **需要避坑或重点留意的换机风险航班**\n\n"
        f"航线对比 JSON：\n```json\n{json.dumps(comp, ensure_ascii=False, indent=2)}\n```"
    )
    return await call_llm_with_fallback(
        [
            {"role": "system", "content": SYSTEM_PROMPT_AVIATION},
            {"role": "user", "content": user_prompt},
        ],
        provider_override=provider_override,
    )


def _extract_grounding_context_for_chat(query: str, include_demo: bool = True) -> dict[str, Any]:
    """Detect flight numbers, registrations, and routes in user chat and inject real local DB facts."""
    upper = query.upper()
    context: dict[str, Any] = {"flights": [], "registrations": [], "routes": []}

    # 1. Detect registrations (e.g. B-919A, A6-EUX)
    reg_matches = re.findall(r"\b(B-\d{3,4}[A-Z0-9]?|[A-Z0-9]{2}-[A-Z0-9]{3,5})\b", upper)
    for reg in list(dict.fromkeys(reg_matches))[:3]:
        info = analyze_registration(reg, days=90, include_demo=include_demo)
        if info["found_in_fleet"] or info["total_records"] > 0:
            info_brief = {k: v for k, v in info.items() if k != "records"}
            info_brief["recent_5"] = info["records"][:5]
            context["registrations"].append(info_brief)

    # 2. Detect flight numbers (e.g. MU5101, CA1501, 3U8881)
    fn_matches = re.findall(r"\b([A-Z]{2}\d{2,4}|[0-9][A-Z]\d{2,4}|[A-Z][0-9]\d{2,4})\b", upper)
    for raw_fn in list(dict.fromkeys(fn_matches))[:3]:
        if raw_fn in AIRCRAFT_TYPES or raw_fn in AIRCRAFT_ALIASES:
            continue
        st = analyze_flight_pattern(raw_fn, days=60, include_demo=include_demo)
        if st.get("found"):
            context["flights"].append({
                "flight_no": st["flight_no"],
                "route": f"{st['origin']['iata']}->{st['destination']['iata']}",
                "total_flights": st["total_flights"],
                "demo_flights": st["demo_flights"],
                "dominant_aircraft": st["dominant_aircraft"],
                "dominant_ratio": st["dominant_ratio"],
                "widebody_rate": st["widebody_rate"],
                "swap_rate": st["swap_rate"],
                "stability_score": st["stability_score"],
                "sample_days": st["sample_days"],
                "available_legs": st["legs"],
                "weekday_summary": st["weekday_summary"],
                "change_point": st["change_point"],
                "special_liveries": [x["livery_name"] for x in st["special_liveries"]],
            })

    # 3. Detect IATA route pair (e.g. SHA-PEK)
    rt_m = re.search(r"\b([A-Z]{3})\s*(?:->|→|-|到|飞)\s*([A-Z]{3})\b", upper)
    if rt_m and rt_m.group(1) in AIRPORTS and rt_m.group(2) in AIRPORTS:
        comp = compare_route(rt_m.group(1), rt_m.group(2), days=60, bidirectional=True, include_demo=include_demo)
        if comp["flight_count"] > 0:
            context["routes"].append(comp)
    else:
        # Chinese city pair heuristic: e.g. "上海飞北京", "北京到广州"
        found_cities = []
        for city_name, codes in CITY_TO_AIRPORTS.items():
            idx = query.find(city_name)
            if idx != -1:
                found_cities.append((idx, city_name, codes))
        found_cities.sort(key=lambda x: x[0])
        if len(found_cities) >= 2:
            c1_codes = found_cities[0][2]
            c2_codes = found_cities[1][2]
            for a in c1_codes:
                for b in c2_codes:
                    if a == b:
                        continue
                    comp = compare_route(a, b, days=60, bidirectional=False, include_demo=include_demo)
                    if comp["flight_count"] > 0:
                        context["routes"].append(comp)

    return context


async def chat_with_aviation_agent(
    messages: list[dict[str, str]],
    include_demo: bool = True,
    provider_override: str | None = None,
) -> dict[str, Any]:
    if not messages:
        return {"ok": False, "error": "消息为空"}
    last_user_msg = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
    grounding = _extract_grounding_context_for_chat(last_user_msg, include_demo=include_demo)

    has_grounding = bool(grounding["flights"] or grounding["registrations"] or grounding["routes"])
    sys_content = SYSTEM_PROMPT_AVIATION
    if has_grounding:
        sys_content += (
            "\n\n以下是系统自动从本地 SQLite 航班库检索到的真实确定性统计事实，请优先依据这些数据回答：\n"
            f"```json\n{json.dumps(grounding, ensure_ascii=False, indent=2)}\n```"
        )
    else:
        sys_content += (
            "\n\n提示：用户本次提问未命中本地数据库中的特定航班号或航线记录，可结合通用民航常识解答，"
            "并提醒用户可输入具体航班号（如 MU5101、CA1501、MU9191）或先导入历史数据获取精准统计。"
        )

    llm_msgs = [{"role": "system", "content": sys_content}] + [
        {"role": m.get("role", "user"), "content": m.get("content", "")}
        for m in messages[-10:]
        if m.get("role") in ("user", "assistant")
    ]
    res = await call_llm_with_fallback(llm_msgs, provider_override=provider_override, temperature=0.5)
    res["grounding_used"] = has_grounding
    return res


async def extract_records_from_screenshot(
    image_bytes: bytes,
    mime_type: str,
    default_flight_no: str = "",
) -> dict[str, Any]:
    """Use Gemini multimodal vision to extract historical flight records from FR24/VariFlight/Umetrip screenshots."""
    cfg = load_settings()["ai"]
    gemini_cfg = cfg.get("providers", {}).get("gemini", {})
    if not (gemini_cfg.get("api_key") or "").strip():
        return {
            "ok": False,
            "error": "截图智能识别需要使用 Google Gemini API（提供免费额度）。请先在「系统设置」中填入 Gemini API Key。",
            "records": [],
        }

    prompt = (
        "你是一个高精度的航班历史记录图片解析器。请仔细识别这张来自 Flightradar24 / Flightera / 航旅纵横 / 飞常准 的截图，"
        "提取其中所有可见的航班执飞历史记录。\n"
        f"如果截图中没有重复显示航班号，默认航班号为：{default_flight_no or '请从图中标题识别'}。\n"
        "请严格只输出一个 JSON 数组（不要输出多余解释文字），每个元素格式如下：\n"
        '[{"flight_no":"MU5101","flight_date":"2026-12-15","origin":"SHA","destination":"PEK","actual_aircraft":"A359","registration":"B-304D","scheduled_aircraft":""}]\n'
        "规则：\n"
        "- flight_date 必须转为 YYYY-MM-DD 格式\n"
        "- actual_aircraft 尽量使用标准 ICAO 机型代码（如 A359, B789, B77W, B748, A388, C919, A333, A321, B738）\n"
        "- 看不清的字段留空字符串，绝对不要编造。"
    )
    try:
        raw = await _call_gemini_native(
            gemini_cfg,
            [{"role": "user", "content": prompt}],
            timeout=60.0,
            temperature=0.1,
            image_bytes=image_bytes,
            image_mime=mime_type or "image/png",
        )
        # Extract JSON array from markdown fenced block or raw text
        m = re.search(r"\[[\s\S]*\]", raw)
        if not m:
            return {"ok": False, "error": f"未能从模型响应中解析出 JSON：{raw[:200]}", "records": []}
        items = json.loads(m.group(0))
        cleaned = []
        for it in items:
            if not isinstance(it, dict):
                continue
            fn = normalize_flight_no(it.get("flight_no") or default_flight_no)
            dt = str(it.get("flight_date") or "").strip()[:10]
            ac = normalize_aircraft_code(it.get("actual_aircraft"))
            if fn and dt and ac:
                cleaned.append({
                    "flight_no": fn,
                    "flight_date": dt,
                    "origin": str(it.get("origin") or "").upper()[:3],
                    "destination": str(it.get("destination") or "").upper()[:3],
                    "scheduled_aircraft": normalize_aircraft_code(it.get("scheduled_aircraft")),
                    "actual_aircraft": ac,
                    "registration": normalize_registration(it.get("registration")),
                })
        return {
            "ok": True,
            "records": cleaned,
            "parsed_count": len(cleaned),
            "model": gemini_cfg.get("model", ""),
        }
    except Exception as exc:
        return {"ok": False, "error": f"Gemini 识图解析失败：{exc}", "records": []}
