"""Deterministic flight pattern analytics engine (zero-hallucination stats)."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend import cz_context, movement_history
from backend.aviation_ref import (
    AIRCRAFT_TYPES,
    get_aircraft_info,
    get_airline_info,
    get_airport_info,
    normalize_flight_no,
    normalize_registration,
)
from backend.database import DB_PATH, get_conn

WEEKDAY_LABELS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _parse_iso_date(ds: str) -> date | None:
    try:
        return date.fromisoformat(ds[:10])
    except Exception:
        return None


def _grade_stability(score: int) -> tuple[str, str]:
    if score >= 88:
        return "S", "高度一致"
    if score >= 74:
        return "A", "较稳定"
    if score >= 55:
        return "B", "有变化"
    return "C", "波动较大"


def _detect_season_crossing(dates: list[date]) -> str:
    """Check if sample spans IATA summer (late Mar) or winter (late Oct) changeover."""
    if len(dates) < 2:
        return ""
    d_min, d_max = min(dates), max(dates)
    notices = []
    for yr in range(d_min.year, d_max.year + 1):
        # Approximate last Sunday of March & October
        mar_end = date(yr, 3, 28)
        oct_end = date(yr, 10, 28)
        if d_min <= mar_end <= d_max:
            notices.append(f"{yr}年3月底民航夏秋换季")
        if d_min <= oct_end <= d_max:
            notices.append(f"{yr}年10月底民航冬春换季")
    if notices:
        return f"当前统计区间跨越 {'、'.join(notices)}，航司排班机型可能出现阶段性切换。"
    return ""


def _build_weekday_summary(weekday_rows: list[dict[str, Any]]) -> str:
    by_dom: dict[str, list[str]] = defaultdict(list)
    for row in weekday_rows:
        if row["total"] >= 2 and row["dominant_pct"] > 50 and row["dominant_aircraft"]:
            by_dom[row["dominant_aircraft"]].append(row["weekday_label"])
    if not by_dom:
        return "暂无足够数据判断星期周期规律。"
    if len(by_dom) == 1:
        ac = next(iter(by_dom.keys()))
        return f"{'、'.join(by_dom[ac])} 已采集记录以 {get_aircraft_info(ac)['short']} 为主。"
    parts = [f"{'、'.join(days)}主力为 {get_aircraft_info(ac)['short']}" for ac, days in by_dom.items()]
    return "按已采集的星期统计，" + "；".join(parts) + "。"


BJT = timezone(timedelta(hours=8))
MIN_RATING_DAYS = 7
FULL_RATING_DAYS = 14


def _today():
    return datetime.now(BJT).date()


def percentage(count, total):
    # Round half up, including ties like 1/16, consistently with Pages.
    return ((2000 * count + total) // (2 * total)) / 10


def score_leg(records):
    """Shared by the SQLite API and Pages build. Input is one leg, newest first."""
    rows = [r for r in records if r.get("actual_aircraft") not in (None, "", "UNKNOWN")]
    sample = len({r["flight_date"] for r in rows})
    total = len(rows)
    unrouted = any("origin" in r and (not r["origin"] or not r.get("destination")) for r in rows)
    if unrouted or sample < MIN_RATING_DAYS:
        return dict(score=None, grade="", label="航段待核" if unrouted else "样本不足", sample_days=sample,
                    change={"detected": False, "severity": "none", "message": ""})
    planned = [r for r in rows if r.get("scheduled_aircraft") not in ("", None, "UNKNOWN")]
    swap_rate = percentage(sum(r["scheduled_aircraft"] != r["actual_aircraft"] for r in planned),
                     len(planned)) if planned else 0
    counts = Counter(r["actual_aircraft"] for r in rows)
    strength = percentage(max(counts.values()), total)
    if sample >= FULL_RATING_DAYS:
        weekdays = defaultdict(Counter)
        for row in rows:
            weekdays[date.fromisoformat(row["flight_date"]).weekday()][row["actual_aircraft"]] += 1
        # A single observation does not establish a recurring weekday pattern.
        repeated = [c for c in weekdays.values() if sum(c.values()) >= 2]
        if repeated and len(repeated) == len(weekdays):
            strength = max(strength, 0.92 * sum(percentage(max(c.values()), sum(c.values()))
                                                 for c in repeated) / len(repeated))
    # Recent change-point detection (last 7 flights vs previous flights)
    change_point: dict[str, Any] = {"detected": False, "severity": "none", "message": ""}
    if total >= 10:
        recent_slice = rows[:7]
        prior_slice = rows[7:]
        rec_dom, rec_cnt = Counter(r["actual_aircraft"] for r in recent_slice).most_common(1)[0]
        pri_dom, pri_cnt = Counter(r["actual_aircraft"] for r in prior_slice).most_common(1)[0]
        rec_ratio = rec_cnt / len(recent_slice)
        pri_ratio = pri_cnt / len(prior_slice)
        if rec_dom != pri_dom and rec_ratio >= 0.65 and pri_ratio >= 0.5:
            rec_wb = get_aircraft_info(rec_dom)["is_widebody"]
            pri_wb = get_aircraft_info(pri_dom)["is_widebody"]
            downgrade = pri_wb and not rec_wb
            change_point = {
                "detected": True,
                "severity": "high" if downgrade else "medium",
                "previous_aircraft": pri_dom,
                "recent_aircraft": rec_dom,
                "recent_ratio": round(rec_ratio * 100, 1),
                "is_downgrade_to_narrowbody": downgrade,
                "message": (
                    f"⚠️ 检测到明显机型切换拐点：此前主力为 {get_aircraft_info(pri_dom)['short']} ({round(pri_ratio*100)}%)，"
                    f"但最近 7 班已有 {rec_cnt} 班改由 {get_aircraft_info(rec_dom)['short']} 执飞"
                    + ("（宽体改窄体，冲宽体需高度警惕！）" if downgrade else "，疑似排班或航季运力调整。")
                ),
            }

    penalty = {"none": 0, "medium": 10, "high": 18}[change_point["severity"]]
    raw = strength * 0.9 + min(10, sample / 3) - swap_rate * 0.65 - penalty
    score = round(max(10, min(100, raw)))
    grade, label = _grade_stability(score)
    return dict(score=score, grade=grade, label=label, sample_days=sample, change=change_point)


def _leg_options(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[(row["origin"] or "", row["destination"] or "")].append(row)
    options = [{"origin": a, "destination": b, "count": len(group),
                "latest": group[0]["flight_date"], "real": any(r["source"] != "demo" for r in group)}
               for (a, b), group in groups.items()]
    options.sort(key=lambda leg: (not leg["real"], not (leg["origin"] and leg["destination"]),
                                  -int(leg["latest"].replace("-", "")), -leg["count"],
                                  leg["origin"], leg["destination"]))
    return options, groups


def analyze_flight_pattern(
    flight_no: str,
    days: int = 60,
    include_demo: bool = True,
    db_path: Path = DB_PATH,
    origin: str | None = None,
    destination: str | None = None,
) -> dict[str, Any]:
    norm_fn = normalize_flight_no(flight_no)
    today = _today()
    cutoff = (today - timedelta(days=max(1, days) - 1)).isoformat()

    with get_conn(db_path) as conn:
        sql = """
            SELECT f.*,
                   fl.cabin_layout, fl.has_wifi, fl.age_years,
                   fl.livery_name, fl.is_special_livery, fl.notes AS fleet_notes, fl.icao_hex
            FROM flight_observations f
            LEFT JOIN aircraft_fleet fl ON f.registration != '' AND f.registration = fl.registration
            WHERE f.flight_no = ? AND f.flight_date BETWEEN ? AND ?
        """
        params: list[Any] = [norm_fn, cutoff, today.isoformat()]
        if not include_demo:
            sql += " AND f.source != 'demo'"
        sql += " ORDER BY f.flight_date DESC, f.id DESC"
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

    legs, groups = _leg_options(rows)
    if legs:
        if origin is None and destination is None:
            origin, destination = legs[0]["origin"], legs[0]["destination"]
        rows = groups.get(((origin or "").upper(), (destination or "").upper()), [])
    if not rows:
        return {
            "flight_no": norm_fn,
            "found": False,
            "legs": legs,
            "total_flights": 0,
            "days": days,
            "include_demo": include_demo,
            "message": f"本地数据库在近 {days} 天内暂无 {norm_fn} 的执飞记录。你可以点击「实时雷达探测」或通过「数据导入」快速补录。",
            "records": [],
        }

    total = len(rows)
    demo_count = sum(1 for r in rows if r["source"] == "demo")
    real_count = total - demo_count

    # Basic route & airline inference from latest record
    latest = rows[0]
    route = next((r for r in rows if r["origin"] and r["destination"] and r["source"] != "demo"), latest)
    origin_code, dest_code = route["origin"], route["destination"]
    airline_info = get_airline_info(latest.get("airline_iata") or norm_fn[:2])

    # Aircraft distribution
    known = [r for r in rows if r["actual_aircraft"] not in ("", "UNKNOWN")]
    ac_counter = Counter(r["actual_aircraft"] for r in known)
    ac_regs: dict[str, set[str]] = defaultdict(set)
    ac_ages: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        code = r["actual_aircraft"]
        if r.get("registration"):
            ac_regs[code].add(r["registration"])
        if r.get("age_years") is not None:
            ac_ages[code].append(float(r["age_years"]))

    distribution = []
    for code, cnt in ac_counter.most_common():
        info = get_aircraft_info(code)
        ages = ac_ages[code]
        distribution.append({
            "aircraft_code": code,
            "aircraft_name": info["name"],
            "short_name": info["short"],
            "is_widebody": bool(info["is_widebody"]),
            "tier": info["tier"],
            "count": cnt,
            "percentage": percentage(cnt, len(known)),
            "avg_age": round(sum(ages) / len(ages), 1) if ages else None,
            "registrations": sorted(ac_regs[code]),
        })

    dominant = distribution[0] if known else {
        "aircraft_code": "UNKNOWN", "aircraft_name": "待核", "percentage": None,
    }
    widebody_count = sum(1 for r in known if r["is_widebody"])
    widebody_rate = percentage(widebody_count, len(known)) if known else None

    # Scheduled vs Actual swap rate
    sched_known = [r for r in known if r.get("scheduled_aircraft") not in (None, "", "UNKNOWN")]
    swapped_rows = [
        r for r in sched_known if r["scheduled_aircraft"] != r["actual_aircraft"]
    ]
    swap_rate = percentage(len(swapped_rows), len(sched_known)) if sched_known else None

    # Current streak (rows are sorted newest first)
    streak_ac = rows[0]["actual_aircraft"]
    streak_days = 0
    for r in rows:
        if r["actual_aircraft"] == streak_ac:
            streak_days += 1
        else:
            break

    # Weekday matrix (Mon..Sun x Aircraft)
    top_aircraft_codes = [d["aircraft_code"] for d in distribution[:6]]
    wd_counts: dict[int, Counter[str]] = {i: Counter() for i in range(7)}
    parsed_dates: list[date] = []
    for r in known:
        dt = _parse_iso_date(r["flight_date"])
        if dt:
            parsed_dates.append(dt)
            wd_counts[dt.weekday()][r["actual_aircraft"]] += 1

    weekday_matrix = []
    for wd in range(7):
        c = wd_counts[wd]
        wd_total = sum(c.values())
        dom_ac = c.most_common(1)[0][0] if wd_total else ""
        dom_pct = round(c[dom_ac] * 100.0 / wd_total, 1) if wd_total and dom_ac else 0.0
        weekday_matrix.append({
            "weekday": wd,
            "weekday_label": WEEKDAY_LABELS[wd],
            "total": wd_total,
            "dominant_aircraft": dom_ac,
            "dominant_pct": dom_pct,
            "counts": {code: c.get(code, 0) for code in top_aircraft_codes},
        })
    weekday_summary = _build_weekday_summary(weekday_matrix)

    evidence = score_leg(rows)
    raw_score = evidence["score"]
    grade, grade_label = evidence["grade"], evidence["label"]
    change_point = evidence["change"]
    if evidence["sample_days"] < FULL_RATING_DAYS:
        weekday_summary = "有效记录不足 14 天，暂不判断星期规律。"

    # Registration & special livery summary
    reg_counter = Counter(r["registration"] for r in rows if r.get("registration"))
    reg_meta: dict[str, dict[str, Any]] = {}
    for r in rows:
        reg = r.get("registration")
        if reg and reg not in reg_meta:
            reg_meta[reg] = r

    registrations_list = []
    special_liveries = []
    for reg, cnt in reg_counter.most_common():
        m = reg_meta[reg]
        item = {
            "registration": reg,
            "aircraft_code": m["actual_aircraft"],
            "aircraft_name": get_aircraft_info(m["actual_aircraft"])["name"],
            "count": cnt,
            "percentage": percentage(cnt, total),
            "last_seen": m["flight_date"],
            "cabin_layout": m.get("cabin_layout") or "",
            "has_wifi": bool(m.get("has_wifi")),
            "age_years": m.get("age_years"),
            "livery_name": m.get("livery_name") or "",
            "is_special_livery": bool(m.get("is_special_livery")),
        }
        registrations_list.append(item)
        if item["is_special_livery"]:
            special_liveries.append(item)

    all_ages = [float(r["age_years"]) for r in rows if r.get("age_years") is not None]
    avg_age = round(sum(all_ages) / len(all_ages), 1) if all_ages else None
    season_notice = _detect_season_crossing(parsed_dates)

    # Deterministic rule-based summary (works without any AI key)
    verdict_parts = [
        f"近 {days} 天共统计 {norm_fn} 执飞 {total} 班（真实 {real_count} / 示例 {demo_count}）。",
        f"主力机型为 {dominant['aircraft_name']} ({dominant['aircraft_code']}，占比 {dominant['percentage']}%)，宽体率 {widebody_rate}%，最近连续 {streak_days} 条记录为 {get_aircraft_info(streak_ac)['short']}。" if known else "机型待核，暂无宽体率。",
    ]
    if len(known) != total:
        verdict_parts.append(f"机型统计仅含 {len(known)} 条已知机型记录。")
    if swap_rate is not None:
        verdict_parts.append(f"计划与实际机型不一致的比例为 {swap_rate}%。")
    if not origin_code or not dest_code:
        verdict_parts = [f"已记录 {total} 条飞机观测，具体航段待核实，不计入航线对比和稳定度评分。"]
    elif raw_score is None:
        verdict_parts.append("样本不足，暂不评级。")
    if change_point["detected"]:
        verdict_parts.append(change_point["message"])
    elif weekday_summary:
        verdict_parts.append(weekday_summary)
    if special_liveries:
        livery_names = "、".join(f"{x['registration']}({x['livery_name']})" for x in special_liveries[:3])
        verdict_parts.append(f"🎨 近期捕获彩绘/明星机出没：{livery_names}。")

    return {
        "flight_no": norm_fn,
        "found": True,
        "legs": legs,
        "sample_days": evidence["sample_days"],
        "days": days,
        "include_demo": include_demo,
        "airline": airline_info,
        "origin": get_airport_info(origin_code),
        "destination": get_airport_info(dest_code),
        "total_flights": total,
        "real_flights": real_count,
        "demo_flights": demo_count,
        "date_range": {
            "from": rows[-1]["flight_date"],
            "to": rows[0]["flight_date"],
        },
        "dominant_aircraft": dominant["aircraft_code"],
        "dominant_aircraft_name": dominant["aircraft_name"],
        "dominant_ratio": dominant["percentage"],
        "widebody_rate": widebody_rate,
        "swap_rate": swap_rate,
        "avg_age": avg_age,
        "stability_score": raw_score,
        "stability_grade": grade,
        "stability_label": grade_label,
        "current_streak": {
            "aircraft": streak_ac,
            "aircraft_name": get_aircraft_info(streak_ac)["name"],
            "days": streak_days,
        },
        "aircraft_distribution": distribution,
        "top_aircraft_codes": top_aircraft_codes,
        "weekday_matrix": weekday_matrix,
        "weekday_summary": weekday_summary,
        "change_point": change_point,
        "season_notice": season_notice,
        "registrations": registrations_list,
        "special_liveries": special_liveries,
        "rule_based_verdict": " ".join(verdict_parts),
        "records": rows,
    }


SAME_CITY_GROUPS: list[tuple[str, set[str]]] = [
    ("北京 (PEK+PKX)", {"PEK", "PKX"}),
    ("上海 (SHA+PVG)", {"SHA", "PVG"}),
    ("成都 (CTU+TFU)", {"CTU", "TFU"}),
    ("东京 (HND+NRT)", {"HND", "NRT"}),
    ("伦敦 (LHR+LGW)", {"LHR", "LGW"}),
]


def _expand_same_city(iata: str, same_city: bool) -> list[str]:
    code = (iata or "").strip().upper()
    if not same_city:
        return [code]
    for _label, grp in SAME_CITY_GROUPS:
        if code in grp:
            return sorted(grp)
    return [code]


def recommendation_score(widebody_rate, stability_score, has_livery):
    if stability_score is None or widebody_rate is None:
        return None
    bonus = 3.0 if has_livery else 0.0
    return round(min(100.0, widebody_rate * 0.55 + stability_score * 0.45 + bonus), 1)


def compare_route(
    origin: str,
    destination: str,
    days: int = 60,
    bidirectional: bool = False,
    same_city: bool = False,
    include_demo: bool = True,
    db_path: Path = DB_PATH,
    movement_roots: tuple[Path, ...] = (),
) -> dict[str, Any]:
    ori = (origin or "").strip().upper()
    dst = (destination or "").strip().upper()
    ori_list = _expand_same_city(ori, same_city)
    dst_list = _expand_same_city(dst, same_city)
    today = _today()
    cutoff = (today - timedelta(days=max(1, days) - 1)).isoformat()

    ori_ph = ",".join("?" for _ in ori_list)
    dst_ph = ",".join("?" for _ in dst_list)

    with get_conn(db_path) as conn:
        if bidirectional:
            cond = f"((origin IN ({ori_ph}) AND destination IN ({dst_ph})) OR (origin IN ({dst_ph}) AND destination IN ({ori_ph})))"
            params: list[Any] = [*ori_list, *dst_list, *dst_list, *ori_list, cutoff]
        else:
            cond = f"(origin IN ({ori_ph}) AND destination IN ({dst_ph}))"
            params = [*ori_list, *dst_list, cutoff]
        sql = f"""
            SELECT DISTINCT flight_no, origin, destination, dep_time_sched
            FROM flight_observations
            WHERE {cond} AND flight_date BETWEEN ? AND ?
        """
        params.append(today.isoformat())
        if not include_demo:
            sql += " AND source != 'demo'"
        flight_rows = conn.execute(sql, params).fetchall()
        pending = {}
        if movement_roots:
            pairs = {(a, b) for a in ori_list for b in dst_list}
            if bidirectional:
                pairs |= {(b, a) for a, b in pairs}
            # Keep demo data and reports without a known model from masking
            # a real movement. Do not mix these receipts into rankings.
            typed = {(day, fn, a, b) for day, fn, a, b, model in conn.execute(f"""
                SELECT flight_date, flight_no, origin, destination, actual_aircraft
                FROM flight_observations
                WHERE {cond} AND flight_date BETWEEN ? AND ? AND source != 'demo'
            """, params) if model in AIRCRAFT_TYPES}
            pending = movement_history.route_pending(
                movement_roots, pairs, cutoff, today.isoformat(), typed)

    seen_flights: dict[tuple[str, str, str], dict[str, str]] = {}
    for r in flight_rows:
        fn = r["flight_no"]
        key = (fn, r["origin"], r["destination"])
        if key not in seen_flights:
            seen_flights[key] = {
                "origin": r["origin"],
                "destination": r["destination"],
                "dep_time_sched": r["dep_time_sched"] or "",
            }

    rankings = []
    for (fn, a, b), meta in seen_flights.items():
        stats = analyze_flight_pattern(fn, days=days, include_demo=include_demo, db_path=db_path, origin=a, destination=b)
        if not stats.get("found"):
            continue
        rankings.append({
            "flight_no": fn,
            "airline": stats["airline"],
            "origin": meta["origin"],
            "destination": meta["destination"],
            "dep_time_sched": meta["dep_time_sched"],
            "total_flights": stats["total_flights"],
            "sample_days": stats["sample_days"],
            "real_flights": stats["real_flights"],
            "demo_flights": stats["demo_flights"],
            "dominant_aircraft": stats["dominant_aircraft"],
            "dominant_aircraft_name": stats["dominant_aircraft_name"],
            "dominant_ratio": stats["dominant_ratio"],
            "widebody_rate": stats["widebody_rate"],
            "swap_rate": stats["swap_rate"],
            "stability_score": stats["stability_score"],
            "stability_grade": stats["stability_grade"],
            "stability_label": stats["stability_label"],
            "has_change_point": stats["change_point"]["detected"],
            "change_point_msg": stats["change_point"]["message"],
            "special_livery_count": len(stats["special_liveries"]),
            "special_liveries": [x["livery_name"] for x in stats["special_liveries"][:2]],
            "recommend_score": recommendation_score(
                stats["widebody_rate"], stats["stability_score"], stats["special_liveries"]
            ),
        })

    rankings.sort(key=lambda x: (
        -(x["recommend_score"] or 0),
        -x["widebody_rate"] if x["widebody_rate"] is not None else 1,
        -x["total_flights"], x["flight_no"], x["origin"], x["destination"],
    ))
    rated = [r for r in rankings if r["stability_score"] is not None]

    best_wb = next((r for r in rated if r["widebody_rate"] >= 60), None)
    most_stable = max(rated, key=lambda x: x["stability_score"]) if rated else None
    riskiest = max((r for r in rated if r["swap_rate"]),
                   key=lambda x: (x["swap_rate"], -x["stability_score"]), default=None)

    return {
        "origin": get_airport_info(ori),
        "destination": get_airport_info(dst),
        "bidirectional": bidirectional,
        "days": days,
        "include_demo": include_demo,
        "flight_count": len(rankings),
        "awaiting_aircraft": pending,
        "cz_context": cz_context.context([root.parent for root in movement_roots], pending, str(today)),
        "best_widebody": best_wb,
        "most_stable": most_stable,
        "highest_risk": riskiest,
        "flights": rankings,
    }


def analyze_registration(
    registration: str,
    days: int = 90,
    include_demo: bool = True,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    reg = normalize_registration(registration)
    cutoff = (date.today() - timedelta(days=max(1, days))).isoformat()

    with get_conn(db_path) as conn:
        fleet_row = conn.execute(
            "SELECT * FROM aircraft_fleet WHERE registration = ?", (reg,)
        ).fetchone()
        sql = """
            SELECT * FROM flight_observations
            WHERE registration = ? AND flight_date >= ?
        """
        params: list[Any] = [reg, cutoff]
        if not include_demo:
            sql += " AND source != 'demo'"
        sql += " ORDER BY flight_date DESC, id DESC"
        flight_rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

    fleet = dict(fleet_row) if fleet_row else None
    route_counter = Counter(
        f"{r['origin']}→{r['destination']}" for r in flight_rows if r.get("origin") and r.get("destination")
    )
    flight_no_counter = Counter(r["flight_no"] for r in flight_rows)

    top_routes = [
        {"route": rt, "count": cnt, "percentage": round(cnt * 100.0 / len(flight_rows), 1)}
        for rt, cnt in route_counter.most_common(6)
    ] if flight_rows else []

    top_flights = [
        {"flight_no": fn, "count": cnt, "percentage": round(cnt * 100.0 / len(flight_rows), 1)}
        for fn, cnt in flight_no_counter.most_common(6)
    ] if flight_rows else []

    return {
        "registration": reg,
        "found_in_fleet": fleet is not None,
        "fleet": fleet,
        "total_records": len(flight_rows),
        "days": days,
        "top_routes": top_routes,
        "top_flights": top_flights,
        "records": flight_rows,
    }


def list_popular_flights(include_demo: bool = True, db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    from backend.services.collector import CN_AIRPORTS_PRIORITY

    cn_airlines = (
        "CA", "MU", "CZ", "HU", "3U", "MF", "ZH", "SC", "9C", "HO", "FM", "GS",
        "KN", "TV", "GJ", "EU", "JD", "NS", "PN", "DR", "AQ", "QW", "UQ", "DZ",
        "BK", "KY", "RY", "GX", "GT", "8L", "A6", "G5", "GY", "JR", "Y8",
        "CX", "HX", "UO", "NX", "CI", "BR", "JX", "LD", "O3",
    )
    ap_sql = ",".join(f"'{a}'" for a in sorted(CN_AIRPORTS_PRIORITY))
    al_sql = ",".join(f"'{a}'" for a in cn_airlines)
    with get_conn(db_path) as conn:
        where = "" if include_demo else "WHERE source != 'demo'"
        rows = conn.execute(
            f"""
            SELECT flight_no, airline_iata, airline_name, origin, destination,
                   COUNT(*) AS cnt,
                   SUM(CASE WHEN is_widebody = 1 THEN 1 ELSE 0 END) AS wb_cnt,
                   MAX(flight_date) AS latest_date,
                   SUM(CASE WHEN source = 'demo' THEN 1 ELSE 0 END) AS demo_cnt
            FROM flight_observations
            {where}
            GROUP BY flight_no
            ORDER BY CASE
                       WHEN origin IN ({ap_sql}) AND destination IN ({ap_sql}) THEN 2
                       WHEN origin IN ({ap_sql}) OR destination IN ({ap_sql}) OR airline_iata IN ({al_sql}) THEN 1
                       ELSE 0
                     END DESC,
                     (cnt - demo_cnt) DESC,
                     CASE WHEN origin != '' AND destination != '' THEN 1 ELSE 0 END DESC,
                     wb_cnt DESC,
                     cnt DESC,
                     flight_no ASC
            LIMIT 30
            """
        ).fetchall()
    return [
        {
            "flight_no": r["flight_no"],
            "airline_name": r["airline_name"],
            "origin": r["origin"],
            "destination": r["destination"],
            "count": r["cnt"],
            "widebody_rate": round(r["wb_cnt"] * 100.0 / r["cnt"], 1) if r["cnt"] else 0.0,
            "latest_date": r["latest_date"],
            "has_real_data": (r["cnt"] - r["demo_cnt"]) > 0,
        }
        for r in rows
    ]


def list_popular_routes(include_demo: bool = True, db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    from backend.services.collector import CN_AIRPORTS_PRIORITY

    ap_sql = ",".join(f"'{a}'" for a in sorted(CN_AIRPORTS_PRIORITY))
    with get_conn(db_path) as conn:
        where = "WHERE origin != '' AND destination != ''"
        if not include_demo:
            where += " AND source != 'demo'"
        rows = conn.execute(
            f"""
            SELECT origin, destination,
                   COUNT(DISTINCT flight_no) AS flight_cnt,
                   COUNT(*) AS record_cnt,
                   SUM(CASE WHEN is_widebody = 1 THEN 1 ELSE 0 END) AS wb_cnt
            FROM flight_observations
            {where}
            GROUP BY origin, destination
            ORDER BY CASE
                       WHEN origin IN ({ap_sql}) AND destination IN ({ap_sql}) THEN 2
                       WHEN origin IN ({ap_sql}) OR destination IN ({ap_sql}) THEN 1
                       ELSE 0
                     END DESC,
                     flight_cnt DESC,
                     record_cnt DESC
            LIMIT 16
            """
        ).fetchall()
    return [
        {
            "origin": r["origin"],
            "origin_name": get_airport_info(r["origin"])["name_zh"],
            "destination": r["destination"],
            "destination_name": get_airport_info(r["destination"])["name_zh"],
            "flight_count": r["flight_cnt"],
            "record_count": r["record_cnt"],
            "widebody_rate": round(r["wb_cnt"] * 100.0 / r["record_cnt"], 1) if r["record_cnt"] else 0.0,
        }
        for r in rows
    ]


def list_special_liveries(db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    with get_conn(db_path) as conn:
        # A correlated subquery on the UNION view can scan the entire fleet
        # twice per livery. Bound values use idx_fr_reg_date on both branches.
        conn.execute("BEGIN")
        fleet = [dict(row) for row in conn.execute(
            "SELECT * FROM aircraft_fleet WHERE is_special_livery=1 ORDER BY aircraft_icao,registration"
        )]
        for item in fleet:
            count, last = conn.execute(
                "SELECT COUNT(*),MAX(flight_date) FROM flight_observations WHERE registration=?",
                (item["registration"],),
            ).fetchone()
            item.update(record_count=count, last_flight_date=last)
    return fleet
