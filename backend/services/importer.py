"""Smart text / CSV / table importer for zero-cost historical flight data ingestion."""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from backend.aviation_ref import (
    AIRCRAFT_ALIASES,
    AIRCRAFT_TYPES,
    AIRPORTS,
    normalize_aircraft_code,
    normalize_flight_no,
    normalize_registration,
)
from backend.database import DB_PATH, get_conn, upsert_flight_record

MONTH_MAP = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}

# Registration regex covering Chinese B-xxxx, US N-xxx, UAE A6-xxx, EU D-/F-/G-/9V-/HL-/JA- etc.
REG_RE = re.compile(
    r"\b(B-\d{3,4}[A-Z0-9]?|[A-Z]{1,2}-[A-Z0-9]{3,5}|A[67]-[A-Z]{3}|9V-[A-Z]{3}|JA\d{3,4}[A-Z]?|HL\d{4}|N\d{1,5}[A-Z]{0,2})\b"
)
FLIGHT_RE = re.compile(r"\b([A-Z]{2}\d{2,4}[A-Z]?|[0-9][A-Z]\d{2,4}[A-Z]?|[A-Z][0-9]\d{2,4}[A-Z]?)\b")
ROUTE_RE = re.compile(r"\b([A-Z]{3})\s*(?:->|→|-|—|/|至|到)\s*([A-Z]{3})\b")


def _extract_date(text: str) -> str:
    # 1. YYYY-MM-DD or YYYY/MM/DD or YYYY.MM.DD
    m = re.search(r"(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})", text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            pass
    # 2. DD Mon YYYY (FR24 style: "15 Dec 2026" or "15 Dec")
    m2 = re.search(r"\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s*(20\d{2})?\b", text, re.I)
    if m2:
        day_i = int(m2.group(1))
        mon_i = MONTH_MAP[m2.group(2)[:3].upper()]
        yr_i = int(m2.group(3)) if m2.group(3) else date.today().year
        try:
            return date(yr_i, mon_i, day_i).isoformat()
        except ValueError:
            pass
    # 3. Mon DD, YYYY
    m3 = re.search(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(\d{1,2}),?\s*(20\d{2})?\b", text, re.I)
    if m3:
        mon_i = MONTH_MAP[m3.group(1)[:3].upper()]
        day_i = int(m3.group(2))
        yr_i = int(m3.group(3)) if m3.group(3) else date.today().year
        try:
            return date(yr_i, mon_i, day_i).isoformat()
        except ValueError:
            pass
    # 4. Chinese date: 2026年12月15日 or 12月15日
    m4 = re.search(r"(?:(20\d{2})年)?(\d{1,2})月(\d{1,2})日?", text)
    if m4:
        yr_i = int(m4.group(1)) if m4.group(1) else date.today().year
        try:
            return date(yr_i, int(m4.group(2)), int(m4.group(3))).isoformat()
        except ValueError:
            pass
    # 5. MM-DD fallback
    m5 = re.search(r"(?<!\d)(\d{1,2})[-/](\d{1,2})(?!\d)", text)
    if m5:
        try:
            return date(date.today().year, int(m5.group(1)), int(m5.group(2))).isoformat()
        except ValueError:
            pass
    return ""


def _extract_aircraft(text: str) -> str:
    upper = text.upper()
    variant = re.search(
        r"(?<![A-Z0-9])(?:B?737(?:-8-?200|-[6-9][A-Z0-9]{2}(?:WL|W|ER)?|[- ]?MAX[- ]?(?:10|[789]))"
        r"|A3(?:19|20|21)-[12]\d{2}N?[XY]?)(?![A-Z0-9])", upper)
    if variant:
        return normalize_aircraft_code(variant[0])
    # Try longest known aliases / codes first with boundary awareness
    candidates = sorted(set(list(AIRCRAFT_TYPES.keys()) + list(AIRCRAFT_ALIASES.keys())), key=len, reverse=True)
    for token in candidates:
        if len(token) < 3:
            continue
        pattern = r"(?<![A-Z0-9])" + re.escape(token) + r"(?![A-Z0-9])"
        if re.search(pattern, upper):
            return normalize_aircraft_code(token)
    return ""


def _try_parse_csv_with_header(raw_text: str) -> list[dict[str, Any]] | None:
    lines = [ln for ln in raw_text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return None
    header_line = lines[0].lower()
    header_keywords = ("flight", "date", "aircraft", "reg", "航班", "日期", "机型", "机号", "注册号")
    if not any(k in header_line for k in header_keywords):
        return None

    delimiter = "\t" if "\t" in lines[0] else ("," if "," in lines[0] else None)
    if not delimiter:
        return None

    reader = csv.DictReader(io.StringIO("\n".join(lines)), delimiter=delimiter)
    if not reader.fieldnames:
        return None

    def pick(row: dict[str, Any], names: tuple[str, ...]) -> str:
        for k, v in row.items():
            if not k or v is None:
                continue
            lk = k.strip().lower()
            for n in names:
                if n in lk:
                    return str(v).strip()
        return ""

    out: list[dict[str, Any]] = []
    for row in reader:
        dt = _extract_date(pick(row, ("date", "日期", "time", "时间")))
        fn = normalize_flight_no(pick(row, ("flight", "航班")))
        ac = normalize_aircraft_code(pick(row, ("actual", "aircraft", "type", "机型", "equip")))
        sched_ac = normalize_aircraft_code(pick(row, ("sched", "计划")))
        reg = normalize_registration(pick(row, ("reg", "tail", "机号", "注册号")))
        ori = pick(row, ("origin", "from", "dep", "起飞", "出发")).upper()[:3]
        dst = pick(row, ("dest", "to", "arr", "到达", "目的")).upper()[:3]
        if dt and ac:
            out.append({
                "flight_no": fn,
                "flight_date": dt,
                "origin": ori,
                "destination": dst,
                "scheduled_aircraft": sched_ac,
                "actual_aircraft": ac,
                "registration": reg,
            })
    return out if out else None


def parse_pasted_text(
    raw_text: str,
    default_flight_no: str = "",
    default_origin: str = "",
    default_dest: str = "",
) -> dict[str, Any]:
    """Parse CSV, TSV, or free-form copy-pasted flight history lines into preview records."""
    text = (raw_text or "").strip()
    if not text:
        return {"records": [], "warnings": ["输入内容为空"], "total_lines": 0, "parsed_count": 0}

    def_fn = normalize_flight_no(default_flight_no)
    def_ori = (default_origin or "").strip().upper()[:3]
    def_dst = (default_dest or "").strip().upper()[:3]

    warnings: list[str] = []
    csv_records = _try_parse_csv_with_header(text)
    if csv_records is not None:
        final_rows = []
        for r in csv_records:
            r["flight_no"] = r["flight_no"] or def_fn
            r["origin"] = r["origin"] or def_ori
            r["destination"] = r["destination"] or def_dst
            if not r["flight_no"]:
                warnings.append(f"跳过缺少航班号的记录：{r['flight_date']} {r['actual_aircraft']}")
                continue
            final_rows.append(r)
        return {
            "records": final_rows,
            "warnings": warnings,
            "total_lines": len(text.splitlines()) - 1,
            "parsed_count": len(final_rows),
            "mode": "csv_header",
        }

    # Line-by-line heuristic parser for FR24 / Flightera / VariFlight / Umetrip pasted lists
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    parsed: list[dict[str, Any]] = []
    for idx, line in enumerate(lines, start=1):
        dt = _extract_date(line)
        if not dt:
            continue
        upper = line.upper()

        reg_m = REG_RE.search(upper)
        reg = normalize_registration(reg_m.group(1)) if reg_m else ""
        # Remove registration before extracting flight number & aircraft so e.g. B-789A doesn't confuse
        clean_for_ac = upper.replace(reg_m.group(0), " ") if reg_m else upper

        ac = _extract_aircraft(clean_for_ac)

        # Route extraction (e.g. SHA-PEK or PEK -> CAN)
        ori, dst = def_ori, def_dst
        rt_m = ROUTE_RE.search(clean_for_ac)
        if rt_m:
            ori, dst = rt_m.group(1), rt_m.group(2)
        else:
            # Look for 2 known airport codes in order
            ap_hits = [tok for tok in re.findall(r"\b[A-Z]{3}\b", clean_for_ac) if tok in AIRPORTS]
            if len(ap_hits) >= 2:
                ori, dst = ap_hits[0], ap_hits[1]

        # Flight number extraction (ignore matches that look like aircraft codes like B789/A359/C919)
        fn = def_fn
        for fm in FLIGHT_RE.finditer(clean_for_ac):
            cand = fm.group(1)
            if cand in AIRCRAFT_TYPES or cand in AIRCRAFT_ALIASES:
                continue
            fn = normalize_flight_no(cand)
            break

        if not fn:
            warnings.append(f"第 {idx} 行识别到日期 {dt}，但缺少航班号（请在上方填写默认航班号）。")
            continue
        if not ac:
            warnings.append(f"第 {idx} 行 ({dt} {fn}) 未识别到机型代码，已跳过。")
            continue

        parsed.append({
            "flight_no": fn,
            "flight_date": dt,
            "origin": ori,
            "destination": dst,
            "scheduled_aircraft": "",
            "actual_aircraft": ac,
            "registration": reg,
        })

    if not parsed and not warnings:
        warnings.append("未能自动解析出有效记录。提示：每行至少包含「日期 + 机型」，例如：2026-12-15 MU5101 SHA-PEK A359 B-304D")

    return {
        "records": parsed,
        "warnings": warnings,
        "total_lines": len(lines),
        "parsed_count": len(parsed),
        "mode": "smart_text",
    }


def commit_imported_records(
    records: list[dict[str, Any]],
    source: str = "manual_import",
    db_path: Path = DB_PATH,
) -> dict[str, int]:
    inserted = 0
    updated = 0
    skipped = 0
    with get_conn(db_path) as conn:
        for rec in records:
            item = dict(rec)
            item["source"] = source
            res = upsert_flight_record(conn, item)
            if res == "inserted":
                inserted += 1
            elif res == "updated":
                updated += 1
            else:
                skipped += 1
    return {"inserted": inserted, "updated": updated, "skipped": skipped}
