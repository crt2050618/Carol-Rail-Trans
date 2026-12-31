"""Aviation reference dictionaries and normalization utilities."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from backend.airframe_registry import LABELS_SINCE, REGISTERED_MODELS, US_CORRECTIONS
from backend.regional_airports import REGIONAL_AIRPORTS

# IATA -> (ICAO, Chinese Name, English Name)
AIRLINES: dict[str, tuple[str, str, str]] = {
    "CA": ("CCA", "中国国航", "Air China"),
    "MU": ("CES", "中国东航", "China Eastern"),
    "CZ": ("CSN", "中国南航", "China Southern"),
    "HU": ("CHH", "海南航空", "Hainan Airlines"),
    "CN": ("GDC", "大新华航空", "Grand China Air"),
    "LT": ("SNG", "龙江航空", "Longjiang Airlines"),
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
    "GY": ("CGZ", "多彩贵州航空", "Colorful Guizhou Airlines"),
    "9D": ("NMG", "天骄航空", "Tian Jiao Airlines"),
    "JR": ("JOY", "幸福航空", "Joy Air"),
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
    "B7": ("UIA", "立荣航空", "UNI Air"),
    "AE": ("MDA", "华信航空", "Mandarin Airlines"),
    "IT": ("TTW", "台湾虎航", "Tigerair Taiwan"),
    "V7": ("VOE", "西班牙沃罗特航空", "Volotea"),
    "SQ": ("SIA", "新加坡航空", "Singapore Airlines"),
    "TR": ("TGW", "酷航", "Scoot"),
    "NH": ("ANA", "全日空", "All Nippon Airways"),
    "JL": ("JAL", "日本航空", "Japan Airlines"),
    "MM": ("APJ", "乐桃航空", "Peach Aviation"),
    "BC": ("SKY", "天马航空", "Skymark Airlines"),
    "GK": ("JJP", "捷星日本", "Jetstar Japan"),
    "HD": ("ADO", "北海道国际航空", "AIRDO"),
    "7G": ("SFJ", "星悦航空", "StarFlyer"),
    "6J": ("SNJ", "空之子航空", "Solaseed Air"),
    "JH": ("FDA", "富士梦幻航空", "Fuji Dream Airlines"),
    "KE": ("KAL", "大韩航空", "Korean Air"),
    "OZ": ("AAR", "韩亚航空", "Asiana Airlines"),
    "7C": ("JJA", "济州航空", "Jeju Air"),
    "TW": ("TWB", "德威航空", "T'way Air"),
    "LJ": ("JNA", "真航空", "Jin Air"),
    "ZE": ("ESR", "易斯达航空", "Eastar Jet"),
    "BX": ("ABL", "釜山航空", "Air Busan"),
    "TG": ("THA", "泰国航空", "Thai Airways"),
    "FD": ("AIQ", "泰国亚洲航空", "Thai AirAsia"),
    "XJ": ("TAX", "泰国亚航X", "Thai AirAsia X"),
    "VZ": ("TVJ", "泰越捷航空", "Thai Vietjet Air"),
    "SL": ("TLM", "泰国狮航", "Thai Lion Air"),
    "AK": ("AXM", "亚洲航空", "AirAsia"),
    "D7": ("XAX", "亚航X", "AirAsia X"),
    "MH": ("MAS", "马来西亚航空", "Malaysia Airlines"),
    "OD": ("MXD", "峇迪航空", "Batik Air Malaysia"),
    "VN": ("HVN", "越南航空", "Vietnam Airlines"),
    "VJ": ("VJC", "越捷航空", "VietJet Air"),
    "9G": ("SPQ", "太阳富国航空", "Sun PhuQuoc Airways"),
    "PR": ("PAL", "菲律宾航空", "Philippine Airlines"),
    "5J": ("CEB", "宿务太平洋航空", "Cebu Pacific"),
    "GA": ("GIA", "印尼鹰航", "Garuda Indonesia"),
    "JT": ("LNI", "印尼狮航", "Lion Air"),
    "QG": ("CTV", "连城航空", "Citilink"),
    "ID": ("BTK", "印尼峇迪航空", "Batik Air"),
    "6E": ("IGO", "靛蓝航空", "IndiGo"),
    "AI": ("AIC", "印度航空", "Air India"),
    "EK": ("UAE", "阿联酋航空", "Emirates"),
    "FZ": ("FDB", "迪拜航空", "flydubai"),
    "G9": ("ABY", "阿拉伯航空", "Air Arabia"),
    "QR": ("QTR", "卡塔尔航空", "Qatar Airways"),
    "EY": ("ETD", "阿提哈德航空", "Etihad Airways"),
    "SV": ("SVA", "沙特阿拉伯航空", "Saudia"),
    "TK": ("THY", "土耳其航空", "Turkish Airlines"),
    "PC": ("PGT", "飞马航空", "Pegasus Airlines"),
    "SU": ("AFL", "俄罗斯航空", "Aeroflot"),
    "S7": ("SBI", "西伯利亚航空", "S7 Airlines"),
    "OM": ("MGL", "蒙古民用航空", "MIAT Mongolian"),
    "KC": ("KZR", "阿斯塔纳航空", "Air Astana"),
    "HY": ("UZB", "乌兹别克航空", "Uzbekistan Airways"),
    "LH": ("DLH", "汉莎航空", "Lufthansa"),
    "AF": ("AFR", "法国航空", "Air France"),
    "BA": ("BAW", "英国航空", "British Airways"),
    "KL": ("KLM", "荷兰皇家航空", "KLM"),
    "LX": ("SWR", "瑞士国际航空", "SWISS"),
    "OS": ("AUA", "奥地利航空", "Austrian Airlines"),
    "AY": ("FIN", "芬兰航空", "Finnair"),
    "SK": ("SAS", "北欧航空", "SAS"),
    "IB": ("IBE", "伊比利亚航空", "Iberia"),
    "VS": ("VIR", "维珍航空", "Virgin Atlantic"),
    "FR": ("RYR", "瑞安航空", "Ryanair"),
    "U2": ("EZY", "易捷航空", "easyJet"),
    "UA": ("UAL", "美国联合航空", "United Airlines"),
    "DL": ("DAL", "达美航空", "Delta Air Lines"),
    "AA": ("AAL", "美国航空", "American Airlines"),
    "AC": ("ACA", "加拿大航空", "Air Canada"),
    # Operating carriers, including regional subcontractors. Historical
    # airline lists still assign e.g. PI to PDT and RW to RPA.
    "9E": ("EDV", "奋进航空", "Endeavor Air"),
    "MQ": ("ENY", "使节航空", "Envoy Air"),
    "OH": ("JIA", "PSA 航空", "PSA Airlines"),
    "PT": ("PDT", "皮德蒙特航空", "Piedmont Airlines"),
    "YX": ("RPA", "共和航空", "Republic Airways"),
    "OO": ("SKW", "天西航空", "SkyWest Airlines"),
    "QX": ("QXE", "地平线航空", "Horizon Air"),
    "QK": ("JZA", "加拿大爵士航空", "Jazz Aviation"),
    "F8": ("FLE", "Flair 航空", "Flair Airlines"),
    "VY": ("VLG", "伏林航空", "Vueling Airlines"),
    "VB": ("VIV", "墨西哥 Viva 航空", "Viva Aerobus"),
    "XN": ("MXA", "墨西哥航空公司 Mexicana", "Mexicana de Aviación"),
    "MX": ("MXY", "微风航空", "Breeze Airways"),
    "PA": ("ABQ", "巴基斯坦蓝色航空", "Airblue"),
    "G3": ("GLO", "巴西戈尔航空", "GOL Linhas Aéreas"),
    "OG": ("OGN", "新西兰 Originair", "Originair"),
    "XE": ("JSX", "JSX 航空", "JSX"),
    "LM": ("LOG", "洛根航空", "Loganair"),
    "TM": ("LAM", "莫桑比克航空", "LAM Mozambique Airlines"),
    "9X": ("FDY", "南方快运航空", "Southern Airways Express"),
    "9K": ("KAP", "海角航空", "Cape Air"),
    "QS": ("TVS", "捷克智慧航空", "Smartwings"),
    "VF": ("TKJ", "土耳其 AJet 航空", "AJet"),
    "SM": ("MSC", "开罗航空", "Air Cairo"),
    "QF": ("QFA", "澳洲航空", "Qantas"),
    "NZ": ("ANZ", "新西兰航空", "Air New Zealand"),
    # Confirmed passenger operators absent or superseded in world_airlines.
    "QP": ("AKJ", "阿卡萨航空", "Akasa Air"),
    "9I": ("LLR", "印度联盟航空", "Alliance Air"),
    "IC": ("GOA", "印度 Fly91 航空", "FLY91"),
    "S5": ("SDG", "印度星航", "Star Air India"),
    "I7": ("IOA", "印度一号航空", "IndiaOne Air"),
    "BS": ("UBG", "孟加拉优速航空", "US-Bangla Airlines"),
    "9P": ("FJL", "真纳航空", "Fly Jinnah"),
    "8M": ("MMA", "缅甸国际航空", "Myanmar Airways International"),
    "7Y": ("MYP", "缅甸曼雅达那蓬航空", "Mann Yadanarpon Airlines"),
    "K7": ("KBZ", "缅甸明格拉航空", "Mingalar Aviation Services"),
    "KR": ("KME", "柬埔寨航空", "Cambodia Airways"),
    "VU": ("VAG", "越旅航空", "Vietravel Airlines"),
    "IU": ("SJV", "印尼超级喷气航空", "Super Air Jet"),
    "RF": ("EOK", "韩国 Aero K 航空", "Aero K"),
    "RS": ("ASV", "首尔航空", "Air Seoul"),
    "WE": ("PTA", "韩国帕拉塔航空", "Parata Air"),
    "YP": ("APZ", "韩国普莱米娅航空", "Air Premia"),
    "ZG": ("TZP", "日本 ZIPAIR 航空", "ZIPAIR Tokyo"),
    "MR": ("MML", "蒙古匈奴航空", "Hunnu Air"),
    "IQ": ("QAZ", "哈萨克 Qazaq 航空", "Qazaq Air"),
    "GF": ("GFA", "海湾航空", "Gulf Air"),
    "RX": ("RXI", "利雅得航空", "Riyadh Air"),
    "AZ": ("ITY", "意大利航空 ITA", "ITA Airways"),
    "SN": ("BEL", "布鲁塞尔航空", "Brussels Airlines"),
    "4Y": ("OCN", "德国探索航空", "Discover Airlines"),
    # Operating codes checked against FAA JO 7340.2 ch. 3 and IATA.
    # BNE is in the 10 Aug 2026 supplement. RW no longer denotes Republic.
    "W4": ("WMT", "马耳他维兹航空", "Wizz Air Malta"),
    "DY": ("NOZ", "挪威航空", "Norwegian Air Shuttle"),
    "D8": ("NSZ", "挪威航空瑞典", "Norwegian Air Sweden"),
    "4Z": ("LNK", "南非 Airlink", "Airlink"),
    "FA": ("SFR", "南非 FlySafair", "FlySafair"),
    "3C": ("CVA", "查塔姆航空", "Air Chathams"),
    "5T": ("AKT", "加拿大北方航空", "Canadian North"),
    "LF": ("VTE", "美国 Contour 航空", "Contour Airlines"),
    "3L": ("ADY", "阿拉伯航空阿布扎比", "Air Arabia Abu Dhabi"),
    "DM": ("DWI", "多米尼加 Arajet", "Arajet"),
    "NO": ("NOS", "意大利 Neos 航空", "Neos"),
    "OB": ("BOV", "玻利维亚航空", "Boliviana de Aviación"),
    "Z2": ("APG", "菲律宾亚洲航空", "Philippines AirAsia"),
    "FS": ("AYN", "哈萨克斯坦 FlyArystan", "FlyArystan"),
    "HH": ("QNT", "乌兹别克斯坦 Qanot Sharq", "Qanot Sharq"),
    "RW": ("RYL", "菲律宾皇家航空", "Royal Air Philippines"),
    "RK": ("RUK", "英国瑞安航空", "Ryanair UK"),
    "IP": ("PAS", "佩利塔航空", "Pelita Air"),
    "EC": ("EJU", "易捷航空欧洲", "easyJet Europe"),
    "G7": ("GJS", "GoJet 航空", "GoJet Airlines"),
    "LS": ("EXS", "Jet2 航空", "Jet2.com"),
    "W6": ("WZZ", "维兹航空", "Wizz Air Hungary"),
    "MY": ("BNE", "婆罗洲航空 AirBorneo", "AirBorneo"),
    # Current operators confirmed against FAA JO 7340.2, chapter 3.
    # Keep the operating callsign even when a previous IATA code was reused.
    "OC": ("ORC", "日本东方空桥航空", "Oriental Air Bridge"),
    "OI": ("HND", "澳大利亚 Hinterland 航空", "Hinterland Aviation"),
    "WM": ("WIA", "迎风群岛航空", "Winair"),
    "BQ": ("SWU", "意大利 SkyAlps 航空", "SkyAlps"),
    "JM": ("JMA", "肯尼亚 Jambojet 航空", "Jambojet"),
    "E2": ("HFA", "海法航空", "airHaifa"),
    "Q2": ("DQA", "马尔代夫国家航空", "Maldivian"),
    "W9": ("WUK", "英国维兹航空", "Wizz Air UK"),
    "VL": ("LHX", "汉莎城市航空", "Lufthansa City Airlines"),
    "XP": ("VXP", "美国 Avelo 航空", "Avelo Airlines"),
    "XZ": ("AEZ", "意大利 Aeroitalia 航空", "Aeroitalia"),
    "YC": ("LLM", "亚马尔航空", "Yamal Airlines"),
    "YL": ("LWA", "利比亚之翼航空", "Libyan Wings"),
    "F3": ("FAD", "沙特阿迪尔航空", "flyadeal"),
    "HZ": ("SHU", "俄罗斯阿芙乐尔航空", "Aurora Airlines"),
    "B9": ("IRB", "伊朗航空旅游公司", "Iran Airtour"),
    "E9": ("EVE", "西班牙 Iberojet 航空", "Iberojet"),
    "JP": ("JTD", "丹麦 Jettime 航空", "Jettime"),
    # The same callsign can now prove an unlisted route using the existing
    # terminal rules. A code table alone never establishes an airport pair.
    "GR": ("AUR", "奥尔德尼航空", "Aurigny Air Services"),
    "8E": ("BRG", "白令航空", "Bering Air"),
    "9R": ("NSE", "哥伦比亚 SATENA 航空", "SATENA"),
    "YW": ("ANE", "西班牙诺斯特姆航空", "Air Nostrum"),
    "AD": ("AZU", "巴西蓝色航空", "Azul"),
    "TO": ("TVF", "法国泛航航空", "Transavia France"),
    "AV": ("AVA", "哥伦比亚航空", "Avianca"),
    "LA": ("LAN", "南美航空智利", "LATAM Airlines Chile"),
    "6H": ("ISR", "以色列 Israir 航空", "Israir"),
    "XQ": ("SXS", "太阳快运航空", "SunExpress"),
    "SA": ("SAA", "南非航空", "South African Airways"),
    "F9": ("FFT", "美国边疆航空", "Frontier Airlines"),
    "G4": ("AAY", "美国忠实航空", "Allegiant Air"),
    "VA": ("VOZ", "维珍澳大利亚航空", "Virgin Australia"),
    "LY": ("ELY", "以色列航空", "El Al"),
    "JU": ("ASL", "塞尔维亚航空", "Air Serbia"),
    "UX": ("AEA", "欧罗巴航空", "Air Europa"),
    "AT": ("RAM", "摩洛哥皇家航空", "Royal Air Maroc"),
    "DG": ("SRQ", "菲律宾 Cebgo 航空", "Cebgo"),
    "5X": ("UPS", "UPS 联合包裹货航", "UPS Airlines"),
    "FX": ("FDX", "联邦快递货航", "FedEx Express"),
    "5Y": ("GTI", "阿特拉斯货航", "Atlas Air"),
    "CV": ("CLX", "卢森堡货航", "Cargolux"),
    "C8": ("ICV", "意大利卢森堡货航", "Cargolux Italia"),
    "7L": ("AZG", "丝绸之路西部货航", "Silk Way West"),
    "K4": ("CKS", "卡利塔货航", "Kalitta Air"),
}

ICAO_TO_IATA_AIRLINE: dict[str, str] = {v[0]: k for k, v in AIRLINES.items()}
# These operators share CA flight numbers. Retain each actual callsign.
SHARED_OPERATORS = {"CCD": "CA", "CNM": "CA", "BJN": "CA"}
ICAO_TO_IATA_AIRLINE.update(SHARED_OPERATORS)

# Obsolete airline pairs in the historical world reference. Only these exact
# labels with a matching operating callsign can be corrected automatically.
LEGACY_NUMBERS = {"LAM": "LM", "GDC": "GDC", "SNG": "V7", "TTW": "TTW",
                  "CCD": "CCD", "CNM": "CNM", "BJN": "BJN", "LLR": "CD",
                  "CQH": "9S", "CUA": "HR", "CBG": "UQ", "CGN": "2Z", "CYZ": "8Y", "ABQ": "ED"}
LEGACY_NUMBERS.update({code: code for code in (
    "AKJ GOA SDG IOA UBG FJL MMA MYP KBZ KME VAG SJV EOK "
    "ASV PTA APZ TZP MML QAZ GFA RXI ITY BEL OCN "
    "WMT NOZ NSZ LNK SFR CVA AKT VTE ADY DWI NOS BOV APG AYN QNT RYL RUK PAS EJU BNE "
    "ORC HND WIA SWU JMA HFA DQA WUK LHX VXP AEZ LLM LWA FAD SHU IRB EVE JTD"
).split()})
# A subset of earlier snapshots labelled the same operators with obsolete
# two-character aliases. In every case the operating callsign must agree.
LEGACY_ALIASES = {"PAS": "6D", "APG": "3D", "RYL": "V5", "ORC": "OI", "LLM": "YL"}
# An old entry such as TCF → S5 cannot identify today's Star Air.
REASSIGNED_IATA = {ICAO_TO_IATA_AIRLINE[code] for code in LEGACY_NUMBERS
                   if code not in SHARED_OPERATORS}

# Keep the actual operating designator for regional services without a
# distinct, reliable two-letter identifier. Do not guess a marketing flight.
ICAO_OPERATORS = {
    "XUM": "Sum Air", "AHX": "天草航空", "STA": "Sita Air",
    "GBA": "Barrier Air", "QLK": "QantasLink", "NWK": "Network Aviation",
    "ROU": "Air Canada Rouge", "RVP": "Sevenair", "WST": "Western Air",
    "DVR": "Divi Divi Air", "LYM": "Key Lime Air / Denver Air Connection",
    "BHA": "Buddha Air", "SZN": "Air Senegal",
    "JTE": "National Jet Express",
    "HOP": "Air France Hop",
    "NAY": "Naysa",
    "SHT": "British Airways Shuttle",
    "TAI": "TACA International Airlines",
    "TVP": "Smartwings Poland",
    "MBU": "Marabu Airlines",
    "VOS": "Vuela El Salvador",
    "HLJ": "Hello Jets",
    "NMA": "Nesma Airlines",
    "PBD": "Pobeda",
    "MNS": "Medsky Airways",
    # Separate the operator from codeshare numbers and ambiguous aliases.
    "JES": "JetSMART Argentina",
    "EFW": "BA Euroflyer",
    "STT": "Western Aircraft / Lanai Air",
    "SUT": "Summit Air",
    "SKP": "SmartLynx Australia",
    "PAG": "Perimeter Aviation",
    "WMA": "Watermakers Air",
    "VFC": "Vietnam Air Services Company",
}

# Standardized ICAO aircraft code -> metadata
AIRCRAFT_TYPES: dict[str, dict[str, Any]] = {
    "A388": {"name": "空客 A380-800", "short": "A380-800", "manufacturer": "Airbus", "is_widebody": True, "tier": "超大型宽体双层"},
    "B748": {"name": "波音 747-8", "short": "747-8", "manufacturer": "Boeing", "is_widebody": True, "tier": "旗舰宽体四发"},
    "B744": {"name": "波音 747-400", "short": "747-400", "manufacturer": "Boeing", "is_widebody": True, "tier": "经典宽体四发"},
    "A35K": {"name": "空客 A350-1000", "short": "A350-1000", "manufacturer": "Airbus", "is_widebody": True, "tier": "新一代旗舰宽体"},
    "A359": {"name": "空客 A350-900", "short": "A350-900", "manufacturer": "Airbus", "is_widebody": True, "tier": "新一代宽体"},
    "B77W": {"name": "波音 777-300ER", "short": "777-300ER", "manufacturer": "Boeing", "is_widebody": True, "tier": "大型远程宽体"},
    "B772": {"name": "波音 777-200", "short": "777-200", "manufacturer": "Boeing", "is_widebody": True, "tier": "远程宽体"},
    "B78X": {"name": "波音 787-10", "short": "787-10", "manufacturer": "Boeing", "is_widebody": True, "tier": "新一代梦想宽体"},
    "B789": {"name": "波音 787-9", "short": "787-9", "manufacturer": "Boeing", "is_widebody": True, "tier": "新一代梦想宽体"},
    "B788": {"name": "波音 787-8", "short": "787-8", "manufacturer": "Boeing", "is_widebody": True, "tier": "中型梦想宽体"},
    "A339": {"name": "空客 A330-900", "short": "A330-900", "manufacturer": "Airbus", "is_widebody": True, "tier": "新一代中型宽体"},
    "A333": {"name": "空客 A330-300", "short": "A330-300", "manufacturer": "Airbus", "is_widebody": True, "tier": "经典中型宽体"},
    "A332": {"name": "空客 A330-200", "short": "A330-200", "manufacturer": "Airbus", "is_widebody": True, "tier": "经典中型宽体"},
    "B763": {"name": "波音 767-300", "short": "767-300", "manufacturer": "Boeing", "is_widebody": True, "tier": "中型宽体"},
    "C919": {"name": "中国商飞 C919", "short": "C919", "manufacturer": "COMAC", "is_widebody": False, "tier": "国产干线窄体明星"},
    "C909": {"name": "中国商飞 C909 (ARJ21)", "short": "C909", "manufacturer": "COMAC", "is_widebody": False, "tier": "国产支线喷气"},
    "A21N": {"name": "空客 A321neo", "short": "A321neo", "manufacturer": "Airbus", "is_widebody": False, "tier": "新一代大型窄体"},
    "A321": {"name": "空客 A321ceo", "short": "A321ceo", "manufacturer": "Airbus", "is_widebody": False, "tier": "大型窄体"},
    "A20N": {"name": "空客 A320neo", "short": "A320neo", "manufacturer": "Airbus", "is_widebody": False, "tier": "新一代主力窄体"},
    "A320": {"name": "空客 A320ceo", "short": "A320ceo", "manufacturer": "Airbus", "is_widebody": False, "tier": "主力窄体"},
    "A319": {"name": "空客 A319ceo", "short": "A319ceo", "manufacturer": "Airbus", "is_widebody": False, "tier": "高原/短程窄体"},
    "B738": {"name": "波音 737-800", "short": "737-800", "manufacturer": "Boeing", "is_widebody": False, "tier": "主力窄体"},
    "B737": {"name": "波音 737-700", "short": "737-700", "manufacturer": "Boeing", "is_widebody": False, "tier": "紧凑窄体"},
    "B739": {"name": "波音 737-900", "short": "737-900", "manufacturer": "Boeing", "is_widebody": False, "tier": "加长窄体"},
    "B752": {"name": "波音 757-200", "short": "757-200", "manufacturer": "Boeing", "is_widebody": False, "tier": "经典远程窄体"},
    "E190": {"name": "巴航工业 E190", "short": "E190", "manufacturer": "Embraer", "is_widebody": False, "tier": "支线喷气"},
    "CRJ9": {"name": "庞巴迪 CRJ-900", "short": "CRJ-900", "manufacturer": "Bombardier", "is_widebody": False, "tier": "支线喷气"},
    "MA60": {"name": "中航西飞 新舟60", "short": "MA60", "manufacturer": "Xian", "is_widebody": False, "tier": "国产支线涡桨"},
}

# One ICAO designator sometimes covers more than one variant. Keep the
# shared name unless the observation supports a more specific distinction.
for _maker, _zh, _models in (
    ("Airbus", "空客", {
        "A318": "A318", "A19N": "A319neo", "BCS1": "A220-100", "BCS3": "A220-300",
        "A306": "A300-600", "A310": "A310", "A338": "A330-800", "A342": "A340-200", "A343": "A340-300",
        "A345": "A340-500", "A346": "A340-600",
    }),
    ("Boeing", "波音", {
        "B732": "737-200", "B733": "737-300", "B734": "737-400", "B735": "737-500",
        "B736": "737-600", "B712": "717-200",
        "B742": "747-200", "B743": "747-300", "B753": "757-300", "B762": "767-200",
        "B764": "767-400ER", "B773": "777-300", "B77L": "777-200LR / 777F",
    }),
    ("Embraer", "巴航工业", {
        "E170": "E170", "E75L": "E175", "E75S": "E175", "E195": "E195",
        "E290": "E190-E2", "E295": "E195-E2",
        "E110": "EMB 110 Bandeirante", "E120": "EMB 120 Brasilia",
        "E135": "ERJ 135 / Legacy", "E145": "ERJ 145", "E45X": "ERJ 145XR",
    }),
    ("ATR", "ATR", {"AT43": "42-300", "AT45": "42-500", "AT46": "42-600",
                    "AT72": "72-200", "AT75": "72-500", "AT76": "72-600"}),
    ("Bombardier", "庞巴迪", {"CRJ1": "CRJ-100", "CRJ2": "CRJ-200", "CRJ7": "CRJ-550 / 700", "CRJX": "CRJ-1000"}),
    ("De Havilland", "德哈维兰", {
        "DH8A": "Dash 8-100", "DH8B": "Dash 8-200", "DH8C": "Dash 8-300", "DH8D": "Dash 8-400",
        "DHC2": "DHC-2 Beaver", "DH2T": "DHC-2 Turbo Beaver", "DHC3": "DHC-3 Otter",
        "DH3T": "DHC-3 Turbo Otter", "DHC6": "DHC-6 Twin Otter",
    }),
    ("AVIC Harbin", "中航哈飞", {"Y12": "运-12", "Y12F": "运-12F"}),
    ("Saab", "萨博", {"SF34": "Saab 340", "SB20": "Saab 2000"}),
    ("Fokker", "福克", {"F50": "Fokker 50", "F70": "Fokker 70", "F100": "Fokker 100"}),
    ("British Aerospace", "英国宇航", {
        "B461": "BAe 146-100", "B462": "BAe 146-200", "B463": "BAe 146-300",
        "RJ70": "Avro RJ70", "RJ85": "Avro RJ85", "RJ1H": "Avro RJ100",
        "JS31": "Jetstream 31", "JS32": "Jetstream 32", "JS41": "Jetstream 41",
    }),
    ("Dornier", "多尼尔", {"D228": "Dornier 228", "D328": "Dornier 328", "J328": "Dornier 328JET"}),
    ("Let", "莱特", {"L410": "L-410 / L-420 Turbolet"}),
    ("Beechcraft", "比奇", {"B190": "Beechcraft 1900"}),
    ("Cessna", "塞斯纳", {"C208": "208 Caravan 系列", "C402": "401 / 402",
                        "C404": "404 Titan", "C408": "408 SkyCourier"}),
    ("Tecnam", "泰克南", {"P212": "P2012 Traveller"}),
    ("Britten-Norman", "布里顿·诺曼", {"BN2P": "BN-2 Islander", "BN2T": "BN-2T Turbine Islander"}),
    ("Fairchild", "费尔柴尔德", {"SW4": "Metro / Merlin IV 系列"}),
    ("CASA", "西班牙航空制造", {"C212": "C-212 Aviocar"}),
    ("Antonov", "安东诺夫", {"A148": "An-148", "A158": "An-158"}),
    ("Sukhoi", "苏霍伊", {"SU95": "Superjet 100-95"}),
    ("Pilatus", "皮拉图斯", {"PC12": "PC-12"}),
    ("McDonnell Douglas", "麦道", {"MD11": "MD-11"}),
):
    for _code, _model in _models.items():
        _wide = _code in {"A306", "A310"} or _code.startswith(("A33", "A34", "B74", "B76", "B77", "MD1"))
        AIRCRAFT_TYPES[_code] = {
            "name": f"{_zh} {_model}", "short": f"ATR {_model}" if _maker == "ATR" else _model,
            "manufacturer": _maker, "is_widebody": _wide, "tier": "宽体" if _wide else "窄体/支线",
        }

REGIONAL_TYPES = frozenset("""
C909 MA60 E170 E75L E75S E190 E195 E290 E295 CRJ2 CRJ7 CRJ9 CRJX
AT43 AT45 AT46 AT72 AT75 AT76 DH8A DH8B DH8C DH8D
Y12 Y12F E120 E135 E145 CRJ1 SF34 SB20 DHC6 F50 F70 F100 D228 D328 J328
B461 B462 B463 RJ70 RJ85 RJ1H JS32 JS41 L410 B190 C208 PC12
SU95 E45X E110 C402 C404 C408 P212 BN2P BN2T DHC2 DH2T DHC3 DH3T SW4 C212 JS31 A148 A158
""".split())

# Boeing lists -700/-800/-900 under 737 NG and -7/-8/-9/-10 under MAX.
# B38M covers both sizes. Only a verified airframe can narrow the label.
for _code in ("B736", "B737", "B738", "B739"):
    AIRCRAFT_TYPES[_code]["series"] = "737 NG"
for _code, _suffix in (("B37M", "7"), ("B38M", "8"), ("B39M", "9"), ("B3XM", "10")):
    AIRCRAFT_TYPES[_code] = {
        "name": f"波音 737 MAX {_suffix}（737-{_suffix} 系列）",
        "short": f"737 MAX {_suffix}", "series": f"737-{_suffix} 系列",
        "manufacturer": "Boeing", "is_widebody": False, "tier": "新一代窄体",
    }

AIRCRAFT_ALIASES: dict[str, str] = {
    "737-8200": "B38M", "737-8-200": "B38M", "737MAX8200": "B38M",
    "737 MAX 7": "B37M", "737 MAX 9": "B39M", "737 MAX 10": "B3XM",
    "A319NEO": "A19N", "A319-NEO": "A19N", "A319CEO": "A319", "A319-CEO": "A319",
    "A320-NEO": "A20N", "A320CEO": "A320", "A320-CEO": "A320",
    "A321-NEO": "A21N", "A321CEO": "A321", "A321-CEO": "A321",
    "737-7": "B37M", "737-8": "B38M", "737-9": "B39M", "737-10": "B3XM",
    "737MAX7": "B37M", "737MAX9": "B39M", "737MAX10": "B3XM",
    "7M7": "B37M", "7M9": "B39M", "7MJ": "B3XM", "338": "A338",
    "777F": "B77L", "777-200LR": "B77L", "77L": "B77L", "77F": "B77L",
    "380": "A388", "A380": "A388", "A380-800": "A388", "388": "A388",
    "748": "B748", "747-8": "B748", "747-8I": "B748", "B747-8": "B748", "74H": "B748",
    "744": "B744", "747-400": "B744", "B747-400": "B744",
    "35K": "A35K", "A350-1000": "A35K", "351": "A35K",
    "359": "A359", "A350-900": "A359", "A350-941": "A359",
    "77W": "B77W", "773": "B773", "777-300ER": "B77W", "B777-300ER": "B77W", "777-300": "B773",
    "772": "B772", "777-200": "B772", "777-200ER": "B772",
    "78J": "B78X", "78X": "B78X", "787-10": "B78X", "B787-10": "B78X",
    "789": "B789", "787-9": "B789", "B787-9": "B789",
    "788": "B788", "787-8": "B788", "B787-8": "B788",
    "339": "A339", "A330-900": "A339",
    "333": "A333", "A330-300": "A333", "33H": "A333", "33L": "A333", "33E": "A333",
    "332": "A332", "A330-200": "A332", "33G": "A332",
    "763": "B763", "767-300": "B763",
    "C919": "C919", "919": "C919", "COMAC C919": "C919", "COMACC919": "C919",
    "ARJ21": "C909", "AJ27": "C909", "ARJ21-700": "C909", "C909": "C909",
    "32Q": "A21N", "A321NEO": "A21N", "A321-271N": "A21N", "A321-251N": "A21N", "321N": "A21N",
    "321": "A321", "A321-200": "A321", "A321-231": "A321",
    "32N": "A20N", "A320NEO": "A20N", "320N": "A20N", "A320-251N": "A20N", "A320-271N": "A20N",
    "320": "A320", "A320-200": "A320", "A320-214": "A320", "A320-232": "A320",
    "319": "A319", "A319-100": "A319",
    "7M8": "B38M", "737MAX8": "B38M", "737 MAX 8": "B38M", "B737-8": "B38M", "B38M": "B38M",
    "738": "B738", "73H": "B738", "737-800": "B738", "B737-800": "B738",
    "73G": "B737", "737-700": "B737", "B737-700": "B737",
    "739": "B739", "737-900": "B739",
    "752": "B752", "757-200": "B752",
    "E90": "E190", "E190": "E190",
    "CRJ550": "CRJ7", "CRJ-550": "CRJ7", "CRJ700": "CRJ7", "CRJ-700": "CRJ7",
    "CR9": "CRJ9", "CRJ900": "CRJ9", "CRJ100": "CRJ1", "CRJ1000": "CRJX",
    "Y-12": "Y12", "Y-12F": "Y12F", "DHC-6": "DHC6", "PC-12": "PC12",
    "ERJ135": "E135", "ERJ-135": "E135", "ERJ145": "E145", "ERJ-145": "E145",
    "ERJ145XR": "E45X", "ERJ-145XR": "E45X", "EMB145XR": "E45X", "EMB-145XR": "E45X",
    "EMB110": "E110", "EMB-110": "E110", "SSJ100": "SU95", "SUPERJET100-95": "SU95",
    "717-200": "B712", "B717": "B712", "P-2012": "P212", "P2012": "P212",
    "CESSNA401": "C402", "CESSNA402": "C402", "CESSNA404": "C404", "CESSNA408": "C408",
    "BN-2T": "BN2T", "BN-2A": "BN2P", "BN-2B": "BN2P", "BN-2ISLANDER": "BN2P",
    "DHC-2": "DHC2", "DHC-3": "DHC3", "TURBOBEAVER": "DH2T", "TURBOOTTER": "DH3T",
    "AN-148": "A148", "AN-158": "A158", "C-212": "C212", "JETSTREAM31": "JS31",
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
    "URC": ("ZWWW", "乌鲁木齐天山", "乌鲁木齐"),
    "SYX": ("ZJSY", "三亚凤凰", "三亚"),
    "HAK": ("ZJHK", "海口美兰", "海口"),
    "TSN": ("ZBTJ", "天津滨海", "天津"),
    "ZUH": ("ZGSD", "珠海金湾", "珠海"),
    "TNA": ("ZSJN", "济南遥墙", "济南"),
    "CGQ": ("ZYCC", "长春龙嘉", "长春"),
    "FOC": ("ZSFZ", "福州长乐", "福州"),
    "SWA": ("ZGOW", "揭阳潮汕", "揭阳"),
    "SJW": ("ZBSJ", "石家庄正定", "石家庄"),
    "KWE": ("ZUGY", "贵阳龙洞堡", "贵阳"),
    "WUX": ("ZSWX", "无锡硕放", "无锡"),
    "NNG": ("ZGNN", "南宁吴圩", "南宁"),
    "TYN": ("ZBYN", "太原武宿", "太原"),
    "HFE": ("ZSOF", "合肥新桥", "合肥"),
    "KHN": ("ZSCN", "南昌昌北", "南昌"),
    "WNZ": ("ZSWZ", "温州龙湾", "温州"),
    "NGB": ("ZSNB", "宁波栎社", "宁波"),
    "CZX": ("ZSCG", "常州奔牛", "常州"),
    "LHW": ("ZLLL", "兰州中川", "兰州"),
    "INC": ("ZLIC", "银川河东", "银川"),
    "XNN": ("ZLXN", "西宁曹家堡", "西宁"),
    "LXA": ("ZULS", "拉萨贡嘎", "拉萨"),
    "NGQ": ("ZUAL", "阿里昆莎", "阿里"),
    "LZY": ("ZUNZ", "林芝米林", "林芝"),
    "RKZ": ("ZURK", "日喀则和平", "日喀则"),
    "BPX": ("ZUBD", "昌都邦达", "昌都"),
    "HTN": ("ZWTN", "和田昆冈", "和田"),
    "KHG": ("ZWSH", "喀什徕宁", "喀什"),
    "YIN": ("ZWYN", "伊犁伊宁", "伊宁"),
    "KRL": ("ZWKL", "库尔勒梨城", "库尔勒"),
    "YUS": ("ZLYS", "玉树巴塘", "玉树"),
    "GOQ": ("ZLGM", "格尔木", "格尔木"),
    "HXD": ("ZLDL", "德令哈", "德令哈"),
    "DCY": ("ZUDC", "稻城亚丁", "稻城"),
    "JZH": ("ZUJZ", "九寨黄龙", "九寨沟"),
    "KGT": ("ZUKD", "康定", "康定"),
    "HYN": ("ZSLQ", "台州路桥", "台州"),
    "SHS": ("ZHJZ", "荆州沙市", "荆州"),
    "YBP": ("ZUYB", "宜宾五粮液", "宜宾"),
    "HET": ("ZBHH", "呼和浩特盛乐", "呼和浩特"),
    "KWL": ("ZGKL", "桂林两江", "桂林"),
    "LJG": ("ZPLJ", "丽江三义", "丽江"),
    "JHG": ("ZPJH", "西双版纳嘎洒", "景洪"),
    "BHY": ("ZGBH", "北海福成", "北海"),
    "YNT": ("ZSYT", "烟台蓬莱", "烟台"),
    "EHU": ("ZHEC", "鄂州花湖", "鄂州"),
    "ZYI": ("ZUZY", "遵义新舟", "遵义"),
    "ENY": ("ZLYA", "延安南泥湾", "延安"),
    "XFN": ("ZHXF", "襄阳刘集", "襄阳"),
    "HKG": ("VHHH", "香港国际", "香港"),
    "MFM": ("VMMC", "澳门国际", "澳门"),
    "TPE": ("RCTP", "台北桃园", "台北"),
    "TSA": ("RCSS", "台北松山", "台北"),
    "KHH": ("RCKH", "高雄小港", "高雄"),
    "KNH": ("RCBS", "金门尚义", "金门"),
    "SIN": ("WSSS", "新加坡樟宜", "新加坡"),
    "HND": ("RJTT", "东京羽田", "东京"),
    "NRT": ("RJAA", "东京成田", "东京"),
    "KIX": ("RJBB", "大阪关西", "大阪"),
    "ITM": ("RJOO", "大阪伊丹", "大阪"),
    "UKB": ("RJBE", "神户机场", "神户"),
    "CTS": ("RJCC", "札幌新千岁", "札幌"),
    "FUK": ("RJFF", "福冈机场", "福冈"),
    "NGO": ("RJGG", "名古屋中部", "名古屋"),
    "OKA": ("ROAH", "冲绳那霸", "那霸"),
    "SDJ": ("RJSS", "仙台机场", "仙台"),
    "KOJ": ("RJFK", "鹿儿岛机场", "鹿儿岛"),
    "ICN": ("RKSI", "首尔仁川", "首尔"),
    "GMP": ("RKSS", "首尔金浦", "首尔"),
    "CJU": ("RKPC", "济州国际", "济州"),
    "PUS": ("RKPK", "釜山金海", "釜山"),
    "CJJ": ("RKTU", "清州国际", "清州"),
    "BKK": ("VTBS", "曼谷素万那普", "曼谷"),
    "DMK": ("VTBD", "曼谷廊曼", "曼谷"),
    "HKT": ("VTSP", "普吉国际", "普吉"),
    "CNX": ("VTCC", "清迈国际", "清迈"),
    "SGN": ("VVTS", "胡志明新山一", "胡志明"),
    "HAN": ("VVNB", "河内内排", "河内"),
    "DAD": ("VVDN", "岘港国际", "岘港"),
    "PQC": ("VVPQ", "富国岛国际", "富国岛"),
    "CGK": ("WIII", "雅加达苏加诺", "雅加达"),
    "DPS": ("WADD", "巴厘岛伍拉赖", "巴厘岛"),
    "KUL": ("WMKK", "吉隆坡国际", "吉隆坡"),
    "PEN": ("WMKP", "槟城国际", "槟城"),
    "BKI": ("WBKK", "亚庇国际", "亚庇"),
    "MNL": ("RPLL", "马尼拉尼诺伊", "马尼拉"),
    "TAG": ("RPSP", "薄荷岛邦劳", "邦劳"),
    "CGY": ("RPMY", "拉金丁安", "卡加延德奥罗"),
    "DEL": ("VIDP", "新德里英迪拉", "新德里"),
    "BOM": ("VABB", "孟买贾特拉帕蒂", "孟买"),
    "DXB": ("OMDB", "迪拜国际", "迪拜"),
    "AUH": ("OMAA", "阿布扎比扎耶德", "阿布扎比"),
    "DOH": ("OTHH", "多哈哈马德", "多哈"),
    "RUH": ("OERK", "利雅得哈立德", "利雅得"),
    "JED": ("OEJN", "吉达阿卜杜勒", "吉达"),
    "SVO": ("UUEE", "莫斯科谢列梅捷沃", "莫斯科"),
    "DME": ("UUDD", "莫斯科多莫杰多沃", "莫斯科"),
    "ALA": ("UAAA", "阿拉木图国际", "阿拉木图"),
    "IST": ("LTFM", "伊斯坦布尔", "伊斯坦布尔"),
    "LHR": ("EGLL", "伦敦希思罗", "伦敦"),
    "LGW": ("EGKK", "伦敦盖特威克", "伦敦"),
    "CDG": ("LFPG", "巴黎戴高乐", "巴黎"),
    "FRA": ("EDDF", "法兰克福", "法兰克福"),
    "MUC": ("EDDM", "慕尼黑国际", "慕尼黑"),
    "AMS": ("EHAM", "阿姆斯特丹", "阿姆斯特丹"),
    "ZRH": ("LSZH", "苏黎世国际", "苏黎世"),
    "VIE": ("LOWW", "维也纳国际", "维也纳"),
    "FCO": ("LIRF", "罗马菲乌米奇诺", "罗马"),
    "MAD": ("LEMD", "马德里巴拉哈斯", "马德里"),
    "SYD": ("YSSY", "悉尼金斯福德", "悉尼"),
    "MEL": ("YMML", "墨尔本国际", "墨尔本"),
    "AKL": ("NZAA", "奥克兰国际", "奥克兰"),
    "LAX": ("KLAX", "洛杉矶国际", "洛杉矶"),
    "SFO": ("KSFO", "旧金山国际", "旧金山"),
    "JFK": ("KJFK", "纽约肯尼迪", "纽约"),
    "EWR": ("KEWR", "纽约纽瓦克", "纽约"),
    "ORD": ("KORD", "芝加哥奥黑尔", "芝加哥"),
    "DFW": ("KDFW", "达拉斯沃斯堡", "达拉斯"),
    "ATL": ("KATL", "亚特兰大哈茨菲尔德", "亚特兰大"),
    "SEA": ("KSEA", "西雅图塔科马", "西雅图"),
    "ANC": ("PANC", "安克雷奇泰德", "安克雷奇"),
    "YVR": ("CYVR", "温哥华国际", "温哥华"),
    "YYZ": ("CYYZ", "多伦多皮尔逊", "多伦多"),
}

AIRPORTS.update(REGIONAL_AIRPORTS)
_CN_ICAO_PREFIXES = {"ZB", "ZG", "ZH", "ZJ", "ZL", "ZP", "ZS", "ZU", "ZW", "ZY"}
CN_AIRPORTS_PRIORITY = {
    code for code, (icao, _, _) in AIRPORTS.items() if icao[:2] in _CN_ICAO_PREFIXES
} | {"HKG", "MFM", "TPE", "KHH"}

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


_WORLD_AIRLINES_CACHE: dict[str, dict[str, list[str]]] | None = None
_WORLD_AIRPORTS_CACHE: dict[str, list[str]] | None = None
_REF_DATA_DIR = Path(__file__).resolve().parent / "data"


def _load_world_airlines() -> dict[str, dict[str, list[str]]]:
    global _WORLD_AIRLINES_CACHE
    if _WORLD_AIRLINES_CACHE is None:
        p = _REF_DATA_DIR / "world_airlines.json"
        if p.exists():
            try:
                _WORLD_AIRLINES_CACHE = json.loads(p.read_text(encoding="utf-8"))
                # Historical reference mistakenly routes Gulf Air (GF) to
                # Barrier Air's GBA. Preserve existing raw GFA observations.
                _WORLD_AIRLINES_CACHE["by_iata"]["GF"] = ["GFA", "Gulf Air", "Bahrain"]
            except Exception:
                _WORLD_AIRLINES_CACHE = {"by_icao": {}, "by_iata": {}}
        else:
            _WORLD_AIRLINES_CACHE = {"by_icao": {}, "by_iata": {}}
    return _WORLD_AIRLINES_CACHE


def _load_world_airports() -> dict[str, list[str]]:
    global _WORLD_AIRPORTS_CACHE
    if _WORLD_AIRPORTS_CACHE is None:
        p = _REF_DATA_DIR / "world_airports.json"
        if p.exists():
            try:
                _WORLD_AIRPORTS_CACHE = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                _WORLD_AIRPORTS_CACHE = {}
        else:
            _WORLD_AIRPORTS_CACHE = {}
    return _WORLD_AIRPORTS_CACHE


def normalize_flight_no(raw: str) -> str:
    """Normalize input flight number like 'mu 5101' or 'CCA1501' -> 'MU5101' / 'CA1501'."""
    cleaned = re.sub(r"[\s\-_]+", "", (raw or "").upper())
    if not cleaned:
        return ""
    # Convert 3-letter ICAO callsign to 2-letter IATA when known (curated table first, then 5,773 worldwide airlines)
    m_icao = re.match(r"^([A-Z]{3})(\d+[A-Z]?)$", cleaned)
    if m_icao:
        prefix, num = m_icao.group(1), m_icao.group(2)
        if prefix in ICAO_OPERATORS:
            return cleaned
        if prefix in ICAO_TO_IATA_AIRLINE:
            return f"{ICAO_TO_IATA_AIRLINE[prefix]}{num}"
        if prefix in {"YCP", "LTU", "KFR"}:
            return cleaned
        wa = _load_world_airlines().get("by_icao", {}).get(prefix)
        if wa and wa[0] and wa[0] not in REASSIGNED_IATA:
            return f"{wa[0]}{num}"
    return cleaned


def legacy_radar_number(number: str, callsign: str, source: str, registration: str = "") -> str:
    """Resolve stale radar labels by positive, same-number operator evidence."""
    if not isinstance(callsign, str) or not isinstance(number, str):
        return ""
    prefix = callsign[:3]
    old = LEGACY_NUMBERS.get(prefix)
    if prefix in LEGACY_ALIASES and number.startswith(LEGACY_ALIASES[prefix]):
        old = LEGACY_ALIASES[prefix]
    if (not old or not number.startswith(old)
            or source not in ("adsb_lol", "adsb_fi", "airplanes_live", "opensky", "adsb_trace", "adsbdb")):
        return ""
    # The old ED label includes unrelated Thai traffic using an ABQ-like
    # callsign. Require the Pakistani registration before changing that label.
    if prefix == "ABQ" and not (registration or "").startswith("AP-"):
        return ""
    n, sign = number[len(old):], callsign[3:]
    if (re.fullmatch(r"\d{1,4}[A-Z]?", n) and re.fullmatch(r"\d{1,4}[A-Z]?", sign)
            and n.lstrip("0") == sign.lstrip("0")):
        return ICAO_TO_IATA_AIRLINE[prefix] + n
    return ""


def legacy_operator_label(number, callsign, source, airline_name):
    """Correct obsolete passenger airline names and SYX's generated callsign."""
    if not isinstance(number, str) or not isinstance(callsign, str):
        return None
    prefix = callsign[:3]
    if (source in {"adsb_lol", "adsb_fi", "opensky", "airplanes_live", "adsb_trace"}
            and prefix in LEGACY_NUMBERS and prefix not in SHARED_OPERATORS
            and re.fullmatch(r"\d{1,4}[A-Z]{0,2}", callsign[3:])):
        code = ICAO_TO_IATA_AIRLINE[prefix]
        if number == code + callsign[3:] and airline_name and airline_name != AIRLINES[code][1]:
            return callsign, AIRLINES[code][1]
    if not re.fullmatch(r"(IT|LT)\d{1,4}[A-Z]?", number):
        return None
    if (number.startswith("LT") and source == "airport_syx" and callsign == "LTU"+number[2:]
            and airline_name == "Air Lituanica"):
        return "SNG"+number[2:], AIRLINES["LT"][1]


def flight_identity(raw: str) -> str:
    """Compare IATA/ICAO aliases without changing radar callsigns or suffixes."""
    number = normalize_flight_no(raw)
    if number.isdigit():
        return number
    return re.sub(r"^([A-Z0-9]{2})0+(?=[0-9]+[A-Z]?$)", r"\1", number)


def flight_no_to_callsign(flight_no: str) -> str:
    """Convert IATA flight number 'MU5101' -> ICAO callsign 'CES5101'."""
    norm = normalize_flight_no(flight_no)
    m = re.match(r"^([A-Z0-9]{2})(\d+[A-Z]?)$", norm)
    if m:
        code, num = m.group(1), m.group(2)
        if code in AIRLINES:
            return f"{AIRLINES[code][0]}{num}"
        wa = _load_world_airlines().get("by_iata", {}).get(code)
        if wa and wa[0]:
            return f"{wa[0]}{num}"
    return norm


def extract_airline_iata(flight_no: str) -> str:
    norm = normalize_flight_no(flight_no)
    if not norm or re.match(r"^\d+$", norm):
        return ""
    m = re.match(r"^([A-Z0-9]{2})\d+[A-Z]?$", norm)
    if m:
        code = m.group(1)
        if code in AIRLINES or code in _load_world_airlines().get("by_iata", {}):
            return code
    m3 = re.match(r"^([A-Z]{3})\d+[A-Z]?$", norm)
    if m3:
        code3 = m3.group(1)
        if code3 in ICAO_OPERATORS or code3 in {"YCP", "LTU", "KFR"}:
            return code3
        if code3 in ICAO_TO_IATA_AIRLINE:
            return ICAO_TO_IATA_AIRLINE[code3]
        wa = _load_world_airlines().get("by_icao", {}).get(code3)
        if wa and wa[0] and wa[0] not in REASSIGNED_IATA:
            return wa[0]
        return code3
    if m:
        return m.group(1)
    return ""


def get_airline_info(code: str) -> dict[str, str]:
    c = (code or "").strip().upper()
    if c in ICAO_OPERATORS:
        return {"iata": c, "icao": c, "name_zh": ICAO_OPERATORS[c], "name_en": ICAO_OPERATORS[c]}
    if c in ICAO_TO_IATA_AIRLINE:
        c = ICAO_TO_IATA_AIRLINE[c]
    if c in AIRLINES:
        icao, zh, en = AIRLINES[c]
        return {"iata": c, "icao": icao, "name_zh": zh, "name_en": en}
    wa = _load_world_airlines()
    if c in wa.get("by_iata", {}):
        icao, name, _country = wa["by_iata"][c]
        return {"iata": c, "icao": icao or c, "name_zh": name, "name_en": name}
    if c in wa.get("by_icao", {}):
        iata, name, _country = wa["by_icao"][c]
        return {"iata": iata or c, "icao": c, "name_zh": name, "name_en": name}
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

    # Manufacturer numbers, e.g. 737-8AS (NG) vs 737-8 (MAX).
    boeing = re.search(r"737-([6-9])[A-Z0-9]{2}(?:WL|W|ER)?(?![A-Z0-9])", compact)
    if boeing:
        return "B73" + boeing[1]
    max_model = re.search(r"737-?MAX-?(10|[789])(?:-?200)?(?!\d)", no_space)
    if max_model:
        return AIRCRAFT_ALIASES["737MAX" + max_model[1]]
    # Recognise engine variants before the four-character family prefix.
    variant = re.search(r"A3(19|20|21)-?(?:[12]\d{2}N(?:X|Y)?|NEO|[12]\d{2}|CEO)(?![A-Z0-9])", no_space)
    if variant:
        return "A" + variant[1] + "N" if "N" in variant[0] else "A3" + variant[1]
    # Avoid reinterpreting an unspecified family as a particular variant.
    if no_space in {"A330", "A330NEO", "A350", "737", "787", "350"}:
        return no_space
    # Model names and aliases in longer descriptions.
    for code, meta in AIRCRAFT_TYPES.items():
        if meta["short"].upper() == compact and compact not in {"E175"}:
            return code
    for alias in sorted(AIRCRAFT_ALIASES.keys(), key=len, reverse=True):
        if len(alias) >= 4 and (alias in compact or alias in no_space):
            return AIRCRAFT_ALIASES[alias]
    for code in AIRCRAFT_TYPES:
        # Do not reinterpret an unrelated four-character designator
        # (e.g. Cirrus SF50) as an embedded three-letter one (Fokker F50).
        if code in no_space and (len(code) >= 4 or re.search(r"\b" + re.escape(code) + r"\b", compact)):
            return code
    return no_space[:10]


def aircraft_display(code):
    """Share registration-specific display names without changing the base ICAO code."""
    info = AIRCRAFT_TYPES[code]
    result = {"short": info["short"], "series": info.get("series", "")}
    if code in REGISTERED_MODELS:
        result.update(variants=REGISTERED_MODELS[code], variants_since=LABELS_SINCE)
    return result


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
    wa = _load_world_airports()
    if c in wa:
        icao, name_en, city = wa[c]
        return {"iata": c, "icao": icao, "name_zh": name_en, "city": city}
    return {"iata": c, "icao": "", "name_zh": c or "未知机场", "city": c or ""}


def normalize_registration(raw: str | None) -> str:
    if not raw:
        return ""
    s = re.sub(r"[^A-Z0-9\-]", "", raw.strip().upper())
    # Common Chinese registration without dash: B919A -> B-919A
    if re.fullmatch(r"B(?:\d{3,4}[A-Z0-9]?|\d[A-Z0-9]{3})", s):
        s = f"B-{s[1:]}"
    return s


# Airframe registers checked against the Mode S addresses in the local
# aircraft index. An operator or a registration prefix is never a match.
_FLEET_TV = "https://flyteam.jp/airline/tibet-airlines/aircrafts"
_FLEET_CZ = "https://flyteam.jp/airline/china-southern-airlines/aircrafts/current?filtercode=a319neo&filtertype=model"
_FLEET_CA = ("https://flyteam.jp/airline/air-china/aircrafts"
             "?filtercode=a319neo&filtertype=model&order=desc&sort=regnumbername")
_FLEET_CX = ("https://flyteam.jp/airline/cathay-pacific-airways/aircrafts/current"
             "?filtercode=777-300&filtertype=model")


# Corrections require the registration, ICAO24 and the specific conflicting
# type. A future reassignment or a different reported model is not a match.
# B-30D8 is also confirmed as A321-271N at flightradar24.com/data/aircraft/b-30d8.
_AIRFRAME_SINCE = {("B-228T", "78240B", "B77L"): "2026-06-01"}
_AIRFRAME_CORRECTIONS = {
    # MSN 66424, also confirmed at https://www.airnavradar.com/data/mode-s/78240B
    ("B-228T", "78240B", "B77L"): ("B38M",
        "https://www.planespotters.net/airframe/boeing-737-max-8-b-228t-china-southern-airlines/e0vyym"),
    ("B-32LD", "782213", "A319"): ("A19N", _FLEET_CA),
    ("B-32M1", "782259", "A319"): ("A19N", _FLEET_CA),
    ("B-32NG", "7822DB", "A319"): ("A19N", _FLEET_CA),
    ("B-32NH", "7822DC", "A319"): ("A19N", _FLEET_CA),
    ("B-32NJ", "7822DD", "A319"): ("A19N", _FLEET_CA),
    ("B-32NX", "782318", "A319"): ("A19N", _FLEET_CA),
    ("B-32QP", "7823AB", "A319"): ("A19N", _FLEET_CA),
    ("B-32QQ", "7823AC", "A319"): ("A19N", _FLEET_CA),
    ("B-32S2", "782442", "A319"): ("A19N", _FLEET_CA),
    ("B-32S3", "782443", "A319"): ("A19N", _FLEET_CA),
    # 777-367 and 777-31H. B-HNR is a 777-367ER and must stay B77W.
    ("B-HNE", "78016D", "B77W"): ("B773", _FLEET_CX),
    ("B-HNF", "78016E", "B77W"): ("B773", _FLEET_CX),
    ("B-HNG", "78016F", "B77W"): ("B773", _FLEET_CX),
    ("B-HNH", "780170", "B77W"): ("B773", _FLEET_CX),
    ("B-HNI", "780171", "B77W"): ("B773", _FLEET_CX),
    ("B-HNJ", "780172", "B77W"): ("B773", _FLEET_CX),
    ("B-HNK", "780173", "B77W"): ("B773", _FLEET_CX),
    ("B-HNM", "7801AF", "B77W"): ("B773", _FLEET_CX),
    ("B-HNN", "7801B0", "B77W"): ("B773", _FLEET_CX),
    ("B-HNO", "7801B7", "B77W"): ("B773", _FLEET_CX),
    ("B-HNP", "7801CC", "B77W"): ("B773", _FLEET_CX),
    ("B-HNQ", "7801DC", "B77W"): ("B773", _FLEET_CX),
    ("B-HNS", "78921B", "B77W"): ("B773", _FLEET_CX),
    ("B-HNU", "78921C", "B77W"): ("B773", _FLEET_CX),
    ("B-HNV", "789235", "B77W"): ("B773", _FLEET_CX),
    ("B-HNW", "789236", "B77W"): ("B773", _FLEET_CX),
    ("B-HNX", "789237", "B77W"): ("B773", _FLEET_CX),
    ("B-328A", "781D13", "A319"): ("A19N", _FLEET_CZ),
    ("B-328C", "781D14", "A319"): ("A19N", _FLEET_CZ),
    ("B-32AU", "781E1E", "A319"): ("A19N", _FLEET_CZ),
    ("B-32HP", "78213E", "A319"): ("A19N", _FLEET_CZ),
    ("B-32JJ", "782186", "A319"): ("A19N", _FLEET_CZ),
    ("B-32JY", "7821B3", "A319"): ("A19N", _FLEET_CZ),
    ("B-32KX", "782202", "A319"): ("A19N", _FLEET_CZ),
    ("B-32LM", "782233", "A319"): ("A19N", _FLEET_CZ),
    ("B-32JM", "78218B", "A319"): ("A19N",
        "https://www.planespotters.net/airframe/airbus-a319neo-b-32jm-west-air/341pq1"),
    ("B-32MF", "782280", "A319"): ("A19N",
        "https://flyteam.jp/registration/B-32MF"),
    # These four are A319-115. The newer A319-153N records below go the other way.
    ("B-320F", "7819D9", "A19N"): ("A319", _FLEET_TV),
    ("B-320G", "7819DA", "A19N"): ("A319", _FLEET_TV),
    ("B-322D", "781AFF", "A19N"): ("A319", _FLEET_TV),
    ("B-323J", "781B77", "A19N"): ("A319", _FLEET_TV),
    ("B-329H", "781D9B", "A319"): ("A19N", _FLEET_TV),
    ("B-32AJ", "781DFA", "A319"): ("A19N", _FLEET_TV),
    ("B-32AK", "781DFB", "A319"): ("A19N", _FLEET_TV),
    ("B-32C0", "781E37", "A319"): ("A19N", _FLEET_TV),
    ("B-32C1", "781E38", "A319"): ("A19N", _FLEET_TV),
    ("B-32E6", "781F4D", "A319"): ("A19N", _FLEET_TV),
    ("B-32E7", "781F4E", "A319"): ("A19N", _FLEET_TV),
    ("B-32FF", "781FD5", "A319"): ("A19N", _FLEET_TV),
    ("B-32GJ", "7820AB", "A319"): ("A19N", _FLEET_TV),
    ("B-32J7", "782162", "A319"): ("A19N", _FLEET_TV),
    ("B-32J8", "782163", "A319"): ("A19N",
        "https://www.flightradar24.com/data/aircraft/b-32j8"),
    ("B-32KJ", "7821E4", "A319"): ("A19N", _FLEET_TV),
    ("B-32KK", "7821E5", "A319"): ("A19N", _FLEET_TV),
    ("B-32LJ", "782221", "A319"): ("A19N", _FLEET_TV),
    ("B-32Q0", "78237D", "A319"): ("A19N", _FLEET_TV),
    ("B-30D8", "781866", "A20N"): (
        "A21N", "https://www.planespotters.net/airframe/airbus-a321neo-b-30d8-sichuan-airlines/rmdl1g"),
    ("B-30EE", "781919", "A20N"): (
        "A21N", "https://www.planespotters.net/airframe/airbus-a321neo-b-30ee-china-southern-airlines/3wvnjq"),
    ("B-329Y", "781DB9", "A319"): (
        "A19N", "https://www.flightradar24.com/data/aircraft/b-329y"),
}


# Verified on Dec 30, 2026. Mode S addresses and registrations can be reused.
# Apply only to dated commercial radar observations matching the entire old
# tuple and the operator, never to historical aircraft pages or airline data.
_DATED_TRANSPONDERS = {
    # Spring Airlines MSN 13306, Airbus A320-251N. A stale radio database
    # labels the same registration PA27 on several independent feeds.
    "782472": ("CQH", "B-32SK", "PA27", "B-32SK", "A20N",
               "https://www.planespotters.net/airframe/airbus-a320neo-b-32sk-spring-airlines/38ojxz"),
    "899145": ("SJX", "B-17010", "AT76", "B-58555", "A35K",
               "https://www.planespotters.net/airframe/airbus-a350-1000-b-58555-starlux-airlines/e5zjnx"),
    "89913F": ("EVA", "B-15237", "DH8C", "B-17889", "B789",
               "https://www.planespotters.net/airframe/boeing-787-9-b-17889-eva-air/38o4lg"),
    "C0616E": ("POE", "C-GKXH", "DH8D", "C-GKXH", "E295",
               "https://www.flightradar24.com/data/aircraft/C-GKXH"),
    "C06173": ("POE", "C-GKXM", "DH8D", "C-GKXM", "E295",
               "https://www.flightradar24.com/data/aircraft/C-GKXM"),
    "C06183": ("POE", "C-GKYC", "DH8D", "C-GKYC", "E295",
               "https://www.flightradar24.com/data/aircraft/C-GKYC"),
}


def dated_airframe(row, day=""):
    """Resolve a stale feed label at read time. Never rewrite the source snapshot."""
    entry = _DATED_TRANSPONDERS.get(row.get("icao_hex"))
    if not entry or row.get("source") not in {"adsb_lol", "adsb_fi", "opensky", "airplanes_live"}:
        return row
    operator, previous, reported, registration, model, url = entry
    cs = row.get("callsign") or ""
    label = row.get("flight_date") or day
    if (row.get("registration") != previous or row.get("actual_aircraft") != reported
            or not re.fullmatch(operator + r"[0-9]{1,4}", cs)
            or flight_identity(cs) != flight_identity(row.get("flight_no"))
            or not isinstance(label, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", label)
            or label < "2026-12-20" or (day and label != day)):
        return row
    from datetime import date
    try:
        date.fromisoformat(label)
    except ValueError:
        return row
    info = get_aircraft_info(model)
    return dict(row, registration=registration, actual_aircraft=model,
                reported_registration=previous, reported_aircraft=reported,
                aircraft_subtype=info["name"], is_widebody=info["is_widebody"],
                model_source="airframe_reference", model_url=url)


def airframe_correction(registration, icao_hex, reported, flight_date=""):
    """Return a verified type and source only for a known registry discrepancy."""
    # Canada re-used the registration and Mode S code. Never apply the
    # A220 delivery to historic Otter observations or to undated lookups.
    if ((registration, icao_hex, reported) == ("C-FHPE", "C01407", "DH3T")
            and isinstance(flight_date, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", flight_date)
            and flight_date >= "2026-01-01"):
        return ("BCS3", "https://www.planespotters.net/airframe/airbus-a220-300-c-fhpe-air-canada/e9xxyq")
    key = (registration, icao_hex, reported)
    # N-numbers (including their derived Mode S addresses) can be reused.
    # B-228T arrived in May 2026. Use only the first full month onwards.
    # Undated lookups refer to the current fleet.
    since = LABELS_SINCE if key in US_CORRECTIONS else _AIRFRAME_SINCE.get(key)
    if since and flight_date:
        from datetime import date
        try:
            if date.fromisoformat(flight_date).isoformat() != flight_date or flight_date < since:
                return None
        except (TypeError, ValueError):
            return None
    return US_CORRECTIONS.get(key) or _AIRFRAME_CORRECTIONS.get(key)


def verified_airframe_variants():
    """Yield documented corrections for current fleet metadata."""
    for catalog in (_AIRFRAME_CORRECTIONS, US_CORRECTIONS):
        for (registration, hx, reported), (variant, _) in catalog.items():
            yield registration, hx, reported, variant


def matching_airframe(known, registration, icao_hex, reported):
    """Compare archive and registry without accepting conflicts between variants."""
    if not known or not registration or known[0] != registration:
        return False
    if known[1] == reported:
        return True
    # A specific documented discrepancy may originate on either side.
    for suspect, confirmed in ((reported, known[1]), (known[1], reported)):
        reference = airframe_correction(registration, icao_hex, suspect)
        if reference and reference[0] == confirmed:
            return True
    return False
