"""Refresh public livery facts. No photo binaries, account keys or flight writes."""
from __future__ import annotations

import argparse
import html
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

import httpx

ROOT = Path(__file__).resolve().parent / "cloud_data"
CATALOG = ROOT / "liveries.json"
BJT = timezone(timedelta(hours=8))
AW = "https://airportwebcams.net/special-liveries/"
SP = "https://spotterlog.ch/special"
WIKI = "https://zh.wikipedia.org/wiki/"
PAGES = dict(MU="中国东方航空", CZ="中国南方航空", CA="中国国际航空", HO="吉祥航空",
             KN="中国联合航空", MF="厦门航空", NS="河北航空", OQ="重庆航空",
             CI="中華航空", BR="長榮航空")
PAGES["3U"] = "四川航空"
ALIASES = {
    "Garuda Indonesia / Indonesia Govt.": "Garuda Indonesia / Indonesia Government",
    "Hainan Airines": "Hainan Airlines", "VietJetAir": "VietJet Air",
    "Tian Jiao Airlines": "Genghis Khan Airlines", "Starlux Airlines": "STARLUX Airlines",
    "GlobalX Air": "GlobalX Airlines", "Air India (formerly Vistara)": "Air India",
    "Egyptair": "EgyptAir", "Delta Airlines": "Delta Air Lines", "KLM": "KLM Royal Dutch Airlines",
    "SAS": "Scandinavian Airlines", "SWISS": "Swiss International Air Lines",
    "GOL Transportes Aereos": "GOL Linhas Aéreas", "S7 Siberia Airlines": "S7 Airlines",
    "Elektra Airways": "Electra Airways", "PIA Pakistan International Airlines": "Pakistan International Airlines",
    "MEA Middle East Airlines": "Middle East Airlines", "JetBlue": "JetBlue Airways",
    "Xizang Airlines": "Tibet Airlines", "REX Regional Express": "Regional Express",
    "Capital Airlines": "Beijing Capital Airlines", "Viva": "Viva Aerobus",
    "Air Do/Hokkaido Airlines": "Air Do",
}
THEMES = {
    "Red (ex-Kung Fu Panda)": "红色涂装",
    "Star Alliance": "星空联盟", "SkyTeam": "天合联盟", "Oneworld": "寰宇一家",
    "Retro": "复古涂装", "Panda Route": "熊猫之路", "Chinese Peony": "中国牡丹",
    "Yunnan Peacock": "云南孔雀", "Flying Honu Sea Turtle": "飞天海龟",
    "Hainan Free Trade Port": "海南自由贸易港", "Love China": "爱 China",
    "Pixar Toy Story Land/Disneyland Shanghai": "上海迪士尼 · 玩具总动员",
    "Beautiful Sichuan": "美丽四川", "Gold Peony": "金牡丹", "Pink Peony": "粉牡丹",
    "Yellow Peony": "黄牡丹", "The World's First C919": "全球首架 C919",
    "China International Import Expo": "中国国际进口博览会 · 进博号",
}
MODELS = {
    "Airbus A380": "Airbus A380-800", "Airbus A330-900neo": "Airbus A330-900",
    "Airbus A330-800neo": "Airbus A330-800", "COMAC ARJ21-700": "COMAC C909 / ARJ21",
    "COMAC C909": "COMAC C909 / ARJ21", "Yakovlev SuperJet 100": "Yakovlev Superjet 100",
}
EXCLUDE = re.compile(
    r"Cargo|DHL |Aviastar|MNG |UPS |Freight|FedEx|Ameriflight|Kalitta|MercadoLibre|Ninja Xpress|"
    r"Postal|ASL Airlines Belgium|Texel|^COMAC$|^Embraer$|SF Airlines|Boeing Executive|"
    r"Government|Elan Express|Aero Expreso|^Central Airlines|^Airbus |^West Atlantic|^Air Bridge|"
    r"^Silk Way|Comlux|Kargo|^Valljet|^RAF-Avia|^Fly Vaayu", re.I)


def plain(raw):
    return " ".join(html.unescape(re.sub("<[^>]*>", " ", raw)).split())


def rows(page):
    return re.findall(r"<tr\b[^>]*>(.*?)</tr>", page, re.S | re.I)


def cells(row):
    return [plain(value) for value in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row, re.S | re.I)]


def clean_theme(theme):
    theme = re.sub(r"\s*\(#NEW.*", "", theme)
    theme = re.sub(r"\s*\(stickers?\)", " · 贴纸", theme, flags=re.I)
    for phrase, title in THEMES.items():
        theme = theme.replace(phrase, title)
    return theme.strip()


def parse_world(page):
    # The site prints both "31-December-2026" and "1-January 2027".
    stamp = re.search(r"Last Updated:\s*(\d{1,2})[- ]([A-Za-z]+)[- ](\d{4})\b", plain(page))
    if not stamp:
        raise ValueError("No source date")
    updated = datetime.strptime("-".join(stamp.groups()), "%d-%B-%Y").date()
    aircraft = {}
    for row in rows(page):
        values = cells(row)
        if len(values) != 5:
            continue
        _, name, model, reg, paint = values
        if (not re.fullmatch("[A-Z0-9-]{5,11}", reg) or name == reg or EXCLUDE.search(name)
                or re.search(r"F\)?$|BCF|BDSF|Beluga|LCF|Antonov|Il-76|QC$|300QT|BBJ|BJ$|BT-67|Merlin|temporary", model)
                or not all(0 < len(s) <= 160 for s in (name, model, paint))):
            continue
        record = (ALIASES.get(name, name), MODELS.get(model, model), clean_theme(paint))
        if reg in aircraft and aircraft[reg] != record:
            raise ValueError("Ambiguous registration: " + reg)
        aircraft[reg] = record
    return updated, aircraft


def wiki_rows(page):
    # Expand rowspans before looking up the status. A missing cell must not
    # shift another aircraft's retirement date into the current row.
    for table in re.findall(r"<table\b.*?</table>", page, re.S):
        lines = rows(table)
        if not lines:
            continue
        head = cells(lines[0])
        if head[1:4] != ["彩绘内容", "机型", "编号"] or "状态" not in head:
            continue
        carry = {}
        for tr in lines[1:]:
            row = {i: t for i, (_, t) in carry.items()}
            carry = {i: (n-1, t) for i, (n, t) in carry.items() if n > 1}
            i = 0
            for attr, value in re.findall(r"<td\b([^>]*)>(.*?)</td>", tr, re.S):
                while i in row:
                    i += 1
                text = re.sub(r"\[\s*\d+\s*\]", "", plain(value)).strip()
                span = re.search(r'rowspan="(\d+)"', attr)
                if span:
                    carry[i] = (int(span[1])-1, text)
                row[i] = text
            if len(row) != len(head) or "/" in row[3]:
                continue
            state = {"现役": "active", "恢复标准涂装": "changed", "退役": "retired"}.get(row[head.index("状态")])
            if state and row[1] and row[2]:
                model = re.sub("空中客车|中国商飞|中國商飛|波音", "", row[2])
                maker = "Airbus " if model.startswith("A") else "COMAC " if model.startswith("C") else "Boeing "
                for reg in re.findall(r"B-[A-Z0-9]{4}(?![A-Z0-9])", row[3]):
                    yield reg, maker + model, row[1].replace(" ", ""), state


def norm(text):
    return re.sub(r"[\W_]|livery|stickers?|贴纸|涂装", "", clean_theme(text).lower())


def agree(a, b):
    # Ignore supplementary translations but never accept a shared aircraft
    # number or flight activity alone as confirmation of a paint scheme.
    def key(text):
        return norm(re.sub(r"[(（][\u3400-\u9fff\s·]+[)）]", "", text)) or norm(text)
    x, y = key(a), key(b)
    return bool(x) and x == y


def recent(day):
    seen = set()
    for path in (ROOT / "flights").glob("????-??-??.json"):
        if day - timedelta(days=29) <= date.fromisoformat(path.stem) <= day:
            for r in json.loads(path.read_bytes()):
                if r.get("source") != "demo":
                    seen.add(((r.get("registration") or "").replace("-", ""), r.get("airline_iata")))
    return seen


def gallery(page):
    """Use only described Commons files with an unambiguous registration."""
    for block in re.findall(r'<(?:figure|li class="gallerybox")[^>]*>.*?</(?:figure|li)>', page, re.S):
        match = re.search(r'href="/wiki/File:([^"]+)"', block)
        if not match:
            continue
        filename = unquote(html.unescape(match[1]))
        regs = set(re.findall(r'(?<![0-9A-Z])B-[0-9A-Z]{4,5}(?![0-9A-Z])', filename))
        if len(regs) == 1 and filename.lower().endswith((".jpg", ".jpeg", ".png")):
            yield regs.pop(), filename, plain(block)


def update(catalog, pages, day, seen):
    stamp, world = parse_world(pages["world"])
    if stamp < date.fromisoformat(catalog["updated"]) or stamp > day:
        raise ValueError("Unexpected source date")
    if len(world) < max(1500, catalog.get("world_count", 0) * .95):
        raise ValueError("Incomplete world catalog")
    airlines = {a["name"]: a for a in catalog["airlines"]}
    index = {r[1]: (a, r) for a in airlines.values() for r in a["planes"]}
    compact = {r.replace("-", "") for r in index}
    status = catalog.setdefault("status", {})
    old_count = len(index)
    conflicts = {}
    def add(name, row):
        reg = row[1]
        if reg.replace("-", "") in compact:
            return
        airline = airlines.setdefault(name, dict(name=name, code="", zh="", planes=[]))
        airline["planes"].append(row)
        index[reg] = airline, row
        compact.add(reg.replace("-", ""))

    for reg, (name, model, theme) in world.items():
        if reg not in index:
            add(name, [model, reg, theme])
        elif (index[reg][0]["name"] != name or index[reg][1][0] != model
              or index[reg][1][2] != theme):
            # New operator, model or paint is a lead, not proof of a repaint.
            conflicts[reg] = [name, model, theme]
    if len(conflicts) > 100:
        raise ValueError("Unusual source churn, review manually")

    # Only reviewed pairs can corroborate an existing translation. Never
    # transfer a historical status between themes on the same airframe.
    wiki = catalog.setdefault("wiki", {})
    for code in ("MU", "CZ"):
        records = list(wiki_rows(pages.get(code, "")))
        if len(records) < 25:
            continue
        for reg, model, paint, state in records:
            if reg not in index:
                add(airlines_by_code(airlines, code)["name"], [model, reg, paint])
            if reg not in index or index[reg][0]["code"] != code:
                continue
            reviewed = catalog["translations"].get(reg)
            if not (agree(index[reg][1][2], paint) or reviewed == [index[reg][1][2], paint]):
                continue
            wiki[reg] = [paint, state, day.isoformat()]

    secondary = {}
    for tr in rows(pages.get("spot", "")):
        fields = cells(tr)
        if len(fields) == 4:
            name, reg, model, theme = fields
            secondary[reg] = ALIASES.get(name, name), theme
    fresh = (day - stamp).days <= 35
    for reg, (a, (_, _, theme)) in index.items():
        if reg in catalog["fixed"] and reg not in world:
            status[reg] = catalog["fixed"][reg]
            continue
        event = wiki.get(reg)
        if event and event[1] in ("retired", "changed"):
            status[reg] = event[1]
            continue
        state = "unknown"
        if reg in world and reg not in conflicts and fresh:
            state = "listed"
            other, second = secondary.get(reg, ("", ""))
            if (a["name"] == other and agree(theme, second)
                    and a["code"] and (reg.replace("-", ""), a["code"]) in seen):
                state = "paired"
            if event and event[1] == "active" and event[2] == day.isoformat():
                state = "active"
        status[reg] = state

    for code in PAGES:
        for reg, filename, caption in gallery(pages.get(code, "")):
            if reg not in index or index[reg][0]["code"] != code:
                continue
            keyword = catalog["captions"].get(reg, index[reg][1][2])
            if len(keyword) >= 2 and norm(keyword) and norm(keyword) in norm(caption):
                catalog["commons"].setdefault(reg, filename)
    for a in airlines.values():
        a["planes"].sort()
    catalog.update(airlines=sorted(airlines.values(), key=lambda a: a["name"]),
                   updated=stamp.isoformat(), checked=day.isoformat(), world_count=len(world),
                   conflicts=conflicts, missing=sorted(set(PAGES).union({"spot"}) - pages.keys()))
    if len(compact) != len(index) or sum(len(a["planes"]) for a in airlines.values()) != len(index):
        raise ValueError("Duplicate registration")
    print(f"Total {len(index)}, new {len(index)-old_count}, conflicts {len(conflicts)}")


def airlines_by_code(airlines, code):
    return next(a for a in airlines.values() if a["code"] == code)


def save(catalog, dest):
    def encode(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    lines = [encode(key) + ":" + encode(value) for key, value in catalog.items() if key != "airlines"]
    lines.append('"airlines":[\n' + ',\n'.join(map(encode, catalog["airlines"])) + '\n]')
    tmp = dest.with_suffix(".tmp")
    tmp.write_bytes(("{\n" + ",\n".join(lines) + "\n}\n").encode())
    tmp.replace(dest)


def download():
    urls = {"world": AW, "spot": SP, **{k: WIKI + v for k, v in PAGES.items()}}
    pages = {}
    with httpx.Client(headers={"User-Agent": "AeroPattern/1.0 (+https://github.com/crt2050618/Carol-Rail-Trans)"},
                      timeout=15, follow_redirects=True) as client:
        for key, url in urls.items():
            try:
                response = client.get(url).raise_for_status()
                pages[key] = response.content.decode("utf-8")
            except (httpx.HTTPError, UnicodeError) as exc:
                if key == "world":
                    raise
                print(f"::warning::{key} unavailable ({type(exc).__name__})")
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429:
                    break
            time.sleep(1)
    return pages


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    current = json.loads(CATALOG.read_bytes())
    today = datetime.now(BJT).date()
    update(current, download(), today, recent(today))
    if args.apply:
        save(current, CATALOG)
