"""Aviation reference dictionaries and normalization utilities."""

from __future__ import annotations

import re
from typing import Any

# IATA -> (ICAO, Chinese Name, English Name)
AIRLINES: dict[str, tuple[str, str, str]] = {
    "CA": ("CCA", "中国国航", "Air China"),
    "MU": ("CES", "中国东航", "China Eastern"),
    "CZ": ("CSN", "中国南航", "China Southern"),
    "HU": ("CHH", "海南航空", "Hainan Airlines"),
    "3U": ("CSC", "四川航空", "Sichuan Airlines"),
    "ZH": ("CSZ", "深圳航空", "Shenzhen Airlines"),
    "MF": ("CXA", "厦门航空", "XiamenAir"),
    "HO": ("DKH", "吉祥航空", "Juneyao Air"),
    "FM": ("CSH", "上海航空", "Shanghai Airlines"),
    "SC": ("CDG", "山东航空", "Shandong Airlines"),
    "EU": ("UEA", "成都航空", "Chengdu Airlines"),
    "9C": ("CQH", "春秋航空", "Spring Airlines"),
    "GS": ("GCR", "天津航空", "Tianjin Airlines"),
    "JD": ("CBJ", "首都航空", "Beijing Capital Airlines"),
    "PN": ("CHB", "西部航空", "West Air"),
    "KN": ("CUA", "中国联航", "China United Airlines"),
    "GJ": ("CDC", "长龙航空", "Loong Air"),
    "KY": ("KNA", "昆明航空", "Kunming Airlines"),
    "TV": ("TBA", "西藏航空", "Tibet Airlines"),
    "OQ": ("CQN", "重庆航空", "Chongqing Airlines"),
    "8L": ("LKE", "祥鹏航空", "Lucky Air"),
    "NS": ("HBH", "河北航空", "Hebei Airlines"),
    "BK": ("OKA", "奥凯航空", "Okay Airways"),
    "DZ": ("EPA", "东海航空", "Donghai Airlines"),
    "DR": ("RLH", "瑞丽航空", "Ruili Airlines"),
    "FU": ("FZA", "福州航空", "Fuzhou Airlines"),
    "Y8": ("YZR", "金鹏航空", "Suparna Airlines"),
    "G5": ("HXA", "华夏航空", "China Express"),
    "UQ": ("CUH", "乌鲁木齐航空", "Urumqi Air"),
    "QW": ("QDA", "青岛航空", "Qingdao Airlines"),
    "AQ": ("JYH", "九元航空", "9 Air"),
    "GT": ("CGH", "桂林航空", "Air Guilin"),
    "RY": ("CJX", "江西航空", "Jiangxi Air"),
    "A6": ("OTC", "湖南航空", "Air Travel"),
    "GX": ("CBG", "北部湾航空", "GX Airlines"),
    "9H": ("CGN", "长安航空", "Air Changan"),
    "O3": ("CSS", "顺丰航空", "SF Airlines"),
    "CF": ("CYZ", "中国邮政航空", "China Postal Airlines"),
    "LD": ("AHK", "香港华民航空", "Air Hong Kong"),
    "HB": ("HGB", "大湾区航空", "Greater Bay Airlines"),
    "CX": ("CPA", "国泰航空", "Cathay Pacific"),
    "HX": ("CRK", "香港航空", "Hong Kong Airlines"),
    "UO": ("HKE", "香港快运", "HK Express"),
    "NX": ("AMU", "澳门航空", "Air Macau"),
    "BR": ("EVA", "长荣航空", "EVA Air"),
    "CI": ("CAL", "中华航空", "China Airlines"),
    "JX": ("SJX", "星宇航空", "STARLUX"),
    "SQ": ("SIA", "新加坡航空", "Singapore Airlines"),
    "TR": ("TGW", "酷航", "Scoot"),
    "NH": ("ANA", "全日空", "All Nippon Airways"),
    "JL": ("JAL", "日本航空", "Japan Airlines"),
    "KE": ("KAL", "大韩航空", "Korean Air"),
    "OZ": ("AAR", "韩亚航空", "Asiana Airlines"),
    "TG": ("THA", "泰国航空", "Thai Airways"),
    "MH": ("MAS", "马来西亚航空", "Malaysia Airlines"),
    "EK": ("UAE", "阿联酋航空", "Emirates"),
    "QR": ("QTR", "卡塔尔航空", "Qatar Airways"),
    "EY": ("ETD", "阿提哈德航空", "Etihad Airways"),
    "TK": ("THY", "土耳其航空", "Turkish Airlines"),
    "LH": ("DLH", "汉莎航空", "Lufthansa"),
    "AF": ("AFR", "法国航空", "Air France"),
    "BA": ("BAW", "英国航空", "British Airways"),
    "KL": ("KLM", "荷兰皇家航空", "KLM"),
    "LX": ("SWR", "瑞士国际航空", "SWISS"),
    "AY": ("FIN", "芬兰航空", "Finnair"),
    "VS": ("VIR", "维珍航空", "Virgin Atlantic"),
    "UA": ("UAL", "美国联合航空", "United Airlines"),
    "DL": ("DAL", "达美航空", "Delta Air Lines"),
    "AA": ("AAL", "美国航空", "American Airlines"),
    "AC": ("ACA", "加拿大航空", "Air Canada"),
    "QF": ("QFA", "澳洲航空", "Qantas"),
    "NZ": ("ANZ", "新西兰航空", "Air New Zealand"),
}

ICAO_TO_IATA_AIRLINE: dict[str, str] = {v[0]: k for k, v in AIRLINES.items()}

# Standardized ICAO aircraft code -> metadata
AIRCRAFT_TYPES: dict[str, dict[str, Any]] = {
    "A388": {"name": "空客 A380-800", "short": "A380", "manufacturer": "Airbus", "is_widebody": True, "tier": "超大型宽体双层"},
    "B748": {"name": "波音 747-8I", "short": "747-8", "manufacturer": "Boeing", "is_widebody": True, "tier": "旗舰宽体四发"},
    "B744": {"name": "波音 747-400", "short": "747-400", "manufacturer": "Boeing", "is_widebody": True, "tier": "经典宽体四发"},
    "A35K": {"name": "空客 A350-1000", "short": "A350-1000", "manufacturer": "Airbus", "is_widebody": True, "tier": "新一代旗舰宽体"},
    "A359": {"name": "空客 A350-900", "short": "A350-900", "manufacturer": "Airbus", "is_widebody": True, "tier": "新一代宽体"},
    "B77W": {"name": "波音 777-300ER", "short": "777-300ER", "manufacturer": "Boeing", "is_widebody": True, "tier": "大型远程宽体"},
    "B772": {"name": "波音 777-200ER", "short": "777-200", "manufacturer": "Boeing", "is_widebody": True, "tier": "远程宽体"},
    "B78X": {"name": "波音 787-10", "short": "787-10", "manufacturer": "Boeing", "is_widebody": True, "tier": "新一代梦想宽体"},
    "B789": {"name": "波音 787-9", "short": "787-9", "manufacturer": "Boeing", "is_widebody": True, "tier": "新一代梦想宽体"},
    "B788": {"name": "波音 787-8", "short": "787-8", "manufacturer": "Boeing", "is_widebody": True, "tier": "中型梦想宽体"},
    "A339": {"name": "空客 A330-900neo", "short": "A330neo", "manufacturer": "Airbus", "is_widebody": True, "tier": "新一代中型宽体"},
    "A333": {"name": "空客 A330-300", "short": "A330-300", "manufacturer": "Airbus", "is_widebody": True, "tier": "经典中型宽体"},
    "A332": {"name": "空客 A330-200", "short": "A330-200", "manufacturer": "Airbus", "is_widebody": True, "tier": "经典中型宽体"},
    "B763": {"name": "波音 767-300ER", "short": "767-300", "manufacturer": "Boeing", "is_widebody": True, "tier": "中型宽体"},
    "C919": {"name": "中国商飞 C919", "short": "C919", "manufacturer": "COMAC", "is_widebody": False, "tier": "国产干线窄体明星"},
    "C909": {"name": "中国商飞 C909 (ARJ21)", "short": "C909", "manufacturer": "COMAC", "is_widebody": False, "tier": "国产支线喷气"},
    "A21N": {"name": "空客 A321neo", "short": "A321neo", "manufacturer": "Airbus", "is_widebody": False, "tier": "新一代大型窄体"},
    "A321": {"name": "空客 A321", "short": "A321", "manufacturer": "Airbus", "is_widebody": False, "tier": "大型窄体"},
    "A20N": {"name": "空客 A320neo", "short": "A320neo", "manufacturer": "Airbus", "is_widebody": False, "tier": "新一代主力窄体"},
    "A320": {"name": "空客 A320", "short": "A320", "manufacturer": "Airbus", "is_widebody": False, "tier": "主力窄体"},
    "A319": {"name": "空客 A319", "short": "A319", "manufacturer": "Airbus", "is_widebody": False, "tier": "高原/短程窄体"},
    "B38M": {"name": "波音 737 MAX 8", "short": "737 MAX 8", "manufacturer": "Boeing", "is_widebody": False, "tier": "新一代主力窄体"},
    "B738": {"name": "波音 737-800", "short": "737-800", "manufacturer": "Boeing", "is_widebody": False, "tier": "主力窄体"},
    "B737": {"name": "波音 737-700", "short": "737-700", "manufacturer": "Boeing", "is_widebody": False, "tier": "紧凑窄体"},
    "B739": {"name": "波音 737-900ER", "short": "737-900", "manufacturer": "Boeing", "is_widebody": False, "tier": "加长窄体"},
    "B752": {"name": "波音 757-200", "short": "757-200", "manufacturer": "Boeing", "is_widebody": False, "tier": "经典远程窄体"},
    "E190": {"name": "巴航工业 E190", "short": "E190", "manufacturer": "Embraer", "is_widebody": False, "tier": "支线喷气"},
    "CRJ9": {"name": "庞巴迪 CRJ-900", "short": "CRJ-900", "manufacturer": "Bombardier", "is_widebody": False, "tier": "支线喷气"},
}

AIRCRAFT_ALIASES: dict[str, str] = {
    "380": "A388", "A380": "A388", "A380-800": "A388", "388": "A388",
    "748": "B748", "747-8": "B748", "747-8I": "B748", "B747-8": "B748", "74H": "B748",
    "744": "B744", "747-400": "B744", "B747-400": "B744",
    "35K": "A35K", "A350-1000": "A35K", "351": "A35K",
    "359": "A359", "350": "A359", "A350": "A359", "A350-900": "A359", "A350-941": "A359",
    "77W": "B77W", "773": "B77W", "777-300ER": "B77W", "B777-300ER": "B77W", "B773": "B77W",
    "772": "B772", "777-200": "B772", "777-200ER": "B772",
    "78J": "B78X", "78X": "B78X", "787-10": "B78X", "B787-10": "B78X",
    "789": "B789", "787-9": "B789", "B787-9": "B789", "787": "B789",
    "788": "B788", "787-8": "B788", "B787-8": "B788",
    "339": "A339", "A330-900": "A339", "A330NEO": "A339",
    "333": "A333", "A330-300": "A333", "A330": "A333", "33H": "A333", "33L": "A333", "33E": "A333",
    "332": "A332", "A330-200": "A332", "33G": "A332",
    "763": "B763", "767-300": "B763",
    "C919": "C919", "919": "C919", "COMAC C919": "C919", "COMACC919": "C919",
    "ARJ21": "C909", "AJ27": "C909", "ARJ21-700": "C909", "C909": "C909",
    "32Q": "A21N", "A321NEO": "A21N", "A321-271N": "A21N", "A321-251N": "A21N", "321N": "A21N",
    "321": "A321", "A321-200": "A321", "A321-231": "A321",
    "32N": "A20N", "A320NEO": "A20N", "320N": "A20N", "A320-251N": "A20N", "A320-271N": "A20N",
    "320": "A320", "A320-200": "A320", "A320-214": "A320", "A320-232": "A320",
    "319": "A319", "A319-100": "A319", "A19N": "A319",
    "7M8": "B38M", "737MAX8": "B38M", "737 MAX 8": "B38M", "B737-8": "B38M", "B38M": "B38M",
    "738": "B738", "73H": "B738", "737-800": "B738", "B737-800": "B738", "737": "B738",
    "73G": "B737", "737-700": "B737", "B737-700": "B737",
    "739": "B739", "737-900": "B739",
    "752": "B752", "757-200": "B752",
    "E90": "E190", "E190": "E190",
    "CR9": "CRJ9", "CRJ900": "CRJ9",
}

# Airport IATA -> (ICAO, Chinese Name, City)
AIRPORTS: dict[str, tuple[str, str, str]] = {
    "PEK": ("ZBAA", "北京首都", "北京"),
    "PKX": ("ZBAD", "北京大兴", "北京"),
    "SHA": ("ZSSS", "上海虹桥", "上海"),
    "PVG": ("ZSPD", "上海浦东", "上海"),
    "CAN": ("ZGGG", "广州白云", "广州"),
    "SZX": ("ZGSZ", "深圳宝安", "深圳"),
    "CTU": ("ZUUU", "成都双流", "成都"),
    "TFU": ("ZUTF", "成都天府", "成都"),
    "CKG": ("ZUCK", "重庆江北", "重庆"),
    "KMG": ("ZPPP", "昆明长水", "昆明"),
    "XIY": ("ZLXY", "西安咸阳", "西安"),
    "HGH": ("ZSHC", "杭州萧山", "杭州"),
    "NKG": ("ZSNJ", "南京禄口", "南京"),
    "XMN": ("ZSAM", "厦门高崎", "厦门"),
    "WUH": ("ZHHH", "武汉天河", "武汉"),
    "CSX": ("ZGHA", "长沙黄花", "长沙"),
    "TAO": ("ZSQD", "青岛胶东", "青岛"),
    "CGO": ("ZHCC", "郑州新郑", "郑州"),
    "DLC": ("ZYTL", "大连周水子", "大连"),
    "SHE": ("ZYTX", "沈阳桃仙", "沈阳"),
    "HRB": ("ZYHB", "哈尔滨太平", "哈尔滨"),
    "URC": ("ZWWW", "乌鲁木齐地窝堡", "乌鲁木齐"),
    "SYX": ("ZJSY", "三亚凤凰", "三亚"),
    "HAK": ("ZJHK", "海口美兰", "海口"),
    "HKG": ("VHHH", "香港国际", "香港"),
    "MFM": ("VMMC", "澳门国际", "澳门"),
    "TPE": ("RCTP", "台北桃园", "台北"),
    "SIN": ("WSSS", "新加坡樟宜", "新加坡"),
    "HND": ("RJTT", "东京羽田", "东京"),
    "NRT": ("RJAA", "东京成田", "东京"),
    "ICN": ("RKSI", "首尔仁川", "首尔"),
    "BKK": ("VTBS", "曼谷素万那普", "曼谷"),
    "DXB": ("OMDB", "迪拜国际", "迪拜"),
    "DOH": ("OTHH", "多哈哈马德", "多哈"),
    "LHR": ("EGLL", "伦敦希思罗", "伦敦"),
    "CDG": ("LFPG", "巴黎戴高乐", "巴黎"),
    "FRA": ("EDDF", "法兰克福", "法兰克福"),
    "AMS": ("EHAM", "阿姆斯特丹", "阿姆斯特丹"),
    "SYD": ("YSSY", "悉尼金斯福德", "悉尼"),
    "LAX": ("KLAX", "洛杉矶国际", "洛杉矶"),
    "SFO": ("KSFO", "旧金山国际", "旧金山"),
    "JFK": ("KJFK", "纽约肯尼迪", "纽约"),
    "ORD": ("KORD", "芝加哥奥黑尔", "芝加哥"),
    "YVR": ("CYVR", "温哥华国际", "温哥华"),
    "YYZ": ("CYYZ", "多伦多皮尔逊", "多伦多"),
    "MEL": ("YMML", "墨尔本国际", "墨尔本"),
    "AKL": ("NZAA", "奥克兰国际", "奥克兰"),
    "KUL": ("WMKK", "吉隆坡国际", "吉隆坡"),
    "KIX": ("RJBB", "大阪关西", "大阪"),
    "IST": ("LTFM", "伊斯坦布尔", "伊斯坦布尔"),
    "ZRH": ("LSZH", "苏黎世国际", "苏黎世"),
    "MUC": ("EDDM", "慕尼黑国际", "慕尼黑"),
    "FCO": ("LIRF", "罗马菲乌米奇诺", "罗马"),
    "MAD": ("LEMD", "马德里巴拉哈斯", "马德里"),
}

# Multi-airport city groups for Chinese & global megacities (e.g. "BJS" / "北京" -> PEK + PKX)
CITY_AIRPORT_GROUPS: dict[str, tuple[str, list[str]]] = {
    "BJS": ("北京全城 (PEK+PKX)", ["PEK", "PKX"]),
    "SHA_ALL": ("上海全城 (SHA+PVG)", ["SHA", "PVG"]),
    "CTU_ALL": ("成都全城 (CTU+TFU)", ["CTU", "TFU"]),
    "TYO": ("东京全城 (HND+NRT)", ["HND", "NRT"]),
    "LON": ("伦敦全城 (LHR+LGW)", ["LHR", "LGW"]),
    "NYC": ("纽约全城 (JFK+EWR+LGA)", ["JFK", "EWR", "LGA"]),
}


def expand_airport_or_city(code: str) -> list[str]:
    """Expand a 3-letter airport code or multi-airport city alias into a list of IATA codes."""
    c = (code or "").strip().upper()
    if c in CITY_AIRPORT_GROUPS:
        return list(CITY_AIRPORT_GROUPS[c][1])
    if c in ("北京", "BJ"):
        return ["PEK", "PKX"]
    if c in ("上海", "SH"):
        return ["SHA", "PVG"]
    if c in ("成都", "CD"):
        return ["CTU", "TFU"]
    return [c] if c else []


def normalize_flight_no(raw: str) -> str:
    """Normalize input flight number like 'mu 5101' or 'CCA1501' -> 'MU5101' / 'CA1501'."""
    cleaned = re.sub(r"[\s\-_]+", "", (raw or "").upper())
    if not cleaned:
        return ""
    # Convert 3-letter ICAO callsign to IATA when recognized (e.g. CES5101 -> MU5101)
    m_icao = re.match(r"^([A-Z]{3})(\d+[A-Z]?)$", cleaned)
    if m_icao and m_icao.group(1) in ICAO_TO_IATA_AIRLINE:
        return f"{ICAO_TO_IATA_AIRLINE[m_icao.group(1)]}{m_icao.group(2)}"
    return cleaned


def flight_no_to_callsign(flight_no: str) -> str:
    """Convert IATA flight number 'MU5101' -> ICAO callsign 'CES5101'."""
    norm = normalize_flight_no(flight_no)
    m = re.match(r"^([A-Z0-9]{2})(\d+[A-Z]?)$", norm)
    if m and m.group(1) in AIRLINES:
        return f"{AIRLINES[m.group(1)][0]}{m.group(2)}"
    return norm


def extract_airline_iata(flight_no: str) -> str:
    norm = normalize_flight_no(flight_no)
    m = re.match(r"^([A-Z0-9]{2})\d+", norm)
    if m and m.group(1) in AIRLINES:
        return m.group(1)
    m3 = re.match(r"^([A-Z]{3})\d+", norm)
    if m3 and m3.group(1) in ICAO_TO_IATA_AIRLINE:
        return ICAO_TO_IATA_AIRLINE[m3.group(1)]
    return norm[:2] if len(norm) >= 2 else ""


def get_airline_info(code: str) -> dict[str, str]:
    c = (code or "").strip().upper()
    if c in ICAO_TO_IATA_AIRLINE:
        c = ICAO_TO_IATA_AIRLINE[c]
    if c in AIRLINES:
        icao, zh, en = AIRLINES[c]
        return {"iata": c, "icao": icao, "name_zh": zh, "name_en": en}
    return {"iata": c, "icao": c, "name_zh": c or "未知航司", "name_en": c or "Unknown"}


def normalize_aircraft_code(raw: str | None) -> str:
    """Normalize aircraft code/text like 'A350-900', '789', 'B787-9' -> 'A359', 'B789'."""
    if not raw:
        return ""
    text = raw.strip().upper()
    # Strip parenthetical notes like "A350-900 (宽体)"
    text = re.sub(r"\(.*?\)", "", text).strip()
    compact = re.sub(r"\s+", " ", text)
    no_space = compact.replace(" ", "")

    if no_space in AIRCRAFT_TYPES:
        return no_space
    if compact in AIRCRAFT_ALIASES:
        return AIRCRAFT_ALIASES[compact]
    if no_space in AIRCRAFT_ALIASES:
        return AIRCRAFT_ALIASES[no_space]

    # Substring fallback for longer descriptive labels like "Airbus A350-941" or "Boeing 787-9 Dreamliner"
    for alias in sorted(AIRCRAFT_ALIASES.keys(), key=len, reverse=True):
        if len(alias) >= 4 and alias in compact:
            return AIRCRAFT_ALIASES[alias]
    for code in AIRCRAFT_TYPES:
        if code in no_space:
            return code
    return no_space[:10]


def get_aircraft_info(code: str | None) -> dict[str, Any]:
    norm = normalize_aircraft_code(code)
    if norm in AIRCRAFT_TYPES:
        info = dict(AIRCRAFT_TYPES[norm])
        info["code"] = norm
        return info
    # Heuristic widebody check for rare variants
    wide_prefixes = ("A33", "A34", "A35", "A38", "B74", "B76", "B77", "B78", "IL9", "MD1")
    is_wb = norm.startswith(wide_prefixes)
    return {
        "code": norm or "UNKNOWN",
        "name": norm or "未知机型",
        "short": norm or "未知",
        "manufacturer": "Unknown",
        "is_widebody": is_wb,
        "tier": "宽体客机" if is_wb else "窄体/其他机型",
    }


def get_airport_info(code: str | None) -> dict[str, str]:
    c = (code or "").strip().upper()
    if c in AIRPORTS:
        icao, name_zh, city = AIRPORTS[c]
        return {"iata": c, "icao": icao, "name_zh": name_zh, "city": city}
    return {"iata": c, "icao": "", "name_zh": c or "未知机场", "city": c or ""}


def normalize_registration(raw: str | None) -> str:
    if not raw:
        return ""
    s = re.sub(r"[^A-Z0-9\-]", "", raw.strip().upper())
    # Common Chinese registration without dash: B919A -> B-919A
    if re.match(r"^B\d{3,4}[A-Z0-9]?$", s):
        s = f"B-{s[1:]}"
    return s
