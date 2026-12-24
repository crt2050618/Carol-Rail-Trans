"""Realistic aviation-enthusiast demo dataset (Chinese widebody shuttles, C919, special liveries, intl flagships).

All flight records inserted here carry source='demo' so users can always distinguish
demo data from real radar/imported data and clear demo records with one click.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

from backend.database import DB_PATH, get_conn, now_iso, upsert_aircraft_fleet, upsert_flight_record

FLEET_REFERENCE: list[dict[str, Any]] = [
    # --- C919 Fleet ---
    {
        "registration": "B-919A",
        "icao_hex": "781EF0",
        "aircraft_icao": "C919",
        "aircraft_name": "中国商飞 C919",
        "airline_iata": "MU",
        "cabin_layout": "C8 Y156 (公务舱2-2大板凳 + 经济舱3-3中间座加宽)",
        "has_wifi": 1,
        "age_years": 3.9,
        "livery_name": "全球首架 C919 专属纪念涂装",
        "is_special_livery": 1,
        "notes": "中国商飞交付全球首架商业运营 C919，飞友必打卡明星机，常驻上海虹桥执行京沪/沪蓉快线。",
    },
    {
        "registration": "B-919C",
        "icao_hex": "782012",
        "aircraft_icao": "C919",
        "aircraft_name": "中国商飞 C919",
        "airline_iata": "MU",
        "cabin_layout": "C8 Y156 (东航标准两舱)",
        "has_wifi": 1,
        "age_years": 3.4,
        "livery_name": "",
        "is_special_livery": 0,
        "notes": "东航第二架 C919，执飞沪蓉与京沪高频航班。",
    },
    {
        "registration": "B-919D",
        "icao_hex": "782120",
        "aircraft_icao": "C919",
        "aircraft_name": "中国商飞 C919",
        "airline_iata": "MU",
        "cabin_layout": "C8 Y156 (东航标准两舱)",
        "has_wifi": 1,
        "age_years": 3.0,
        "livery_name": "",
        "is_special_livery": 0,
        "notes": "东航 C919 机队主力。",
    },
    {
        "registration": "B-919X",
        "icao_hex": "782510",
        "aircraft_icao": "C919",
        "aircraft_name": "中国商飞 C919 (延程型)",
        "airline_iata": "CA",
        "cabin_layout": "C8 Y150 (国航定制宽松经济舱间距)",
        "has_wifi": 1,
        "age_years": 2.3,
        "livery_name": "国航首架五星红旗 C919",
        "is_special_livery": 1,
        "notes": "身披五星红旗的国航首架 C919 延程型，常执飞北京首都—上海虹桥/杭州。",
    },
    {
        "registration": "B-919J",
        "icao_hex": "782515",
        "aircraft_icao": "C919",
        "aircraft_name": "中国商飞 C919",
        "airline_iata": "CZ",
        "cabin_layout": "C8 W18 Y138 (南航三舱含明珠经济舱)",
        "has_wifi": 1,
        "age_years": 2.3,
        "livery_name": "南航首架 C919",
        "is_special_livery": 1,
        "notes": "唯一采用三舱布局的 C919，常执飞广州—上海虹桥/杭州。",
    },
    # --- China Eastern Widebodies & Liveries ---
    {
        "registration": "B-304D",
        "icao_hex": "78149A",
        "aircraft_icao": "A359",
        "aircraft_name": "空客 A350-900",
        "airline_iata": "MU",
        "cabin_layout": "F4 C36 W32 Y216 (1-2-1 豪华包厢带滑门)",
        "has_wifi": 1,
        "age_years": 7.5,
        "livery_name": "",
        "is_special_livery": 0,
        "notes": "东航旗舰 A350-900，配备独立拉门套间与全舱高速 Wi-Fi。",
    },
    {
        "registration": "B-305X",
        "icao_hex": "78152B",
        "aircraft_icao": "A359",
        "aircraft_name": "空客 A350-900",
        "airline_iata": "MU",
        "cabin_layout": "F4 C36 W32 Y216 (1-2-1 豪华包厢带滑门)",
        "has_wifi": 1,
        "age_years": 7.1,
        "livery_name": "",
        "is_special_livery": 0,
        "notes": "东航京沪快线主力宽体。",
    },
    {
        "registration": "B-323H",
        "icao_hex": "781B92",
        "aircraft_icao": "A359",
        "aircraft_name": "空客 A350-900",
        "airline_iata": "MU",
        "cabin_layout": "F4 C36 W32 Y216 (1-2-1 豪华包厢带滑门)",
        "has_wifi": 1,
        "age_years": 5.2,
        "livery_name": "",
        "is_special_livery": 0,
        "notes": "机龄较新的东航 A350-900。",
    },
    {
        "registration": "B-2001",
        "icao_hex": "780CAE",
        "aircraft_icao": "B77W",
        "aircraft_name": "波音 777-300ER",
        "airline_iata": "MU",
        "cabin_layout": "F6 C52 Y258 (1-2-1 反鱼骨平躺)",
        "has_wifi": 1,
        "age_years": 12.1,
        "livery_name": "",
        "is_special_livery": 0,
        "notes": "中国东方航空 777-300ER。",
    },
    {
        "registration": "B-2002",
        "aircraft_icao": "B77W",
        "aircraft_name": "波音 777-300ER",
        "airline_iata": "MU",
        "livery_name": "中国国际进口博览会 · 进博号",
        "is_special_livery": 1,
        "notes": "进博号彩绘首航照片 https://www.jetphotos.com/photo/9770910",
    },
    {
        "registration": "B-5976",
        "icao_hex": "780D84",
        "aircraft_icao": "A333",
        "aircraft_name": "空客 A330-300",
        "airline_iata": "MU",
        "cabin_layout": "C32 Y262 (1-2-1 反鱼骨，33L 新舱)",
        "has_wifi": 1,
        "age_years": 9.8,
        "livery_name": "迪士尼·玩具总动员彩绘",
        "is_special_livery": 1,
        "notes": "东航超人气迪士尼主题彩绘，机舱内饰亦有巴斯光年与胡迪元素。",
    },
    # --- Air China Flagships (747-8, A350, 77W) ---
    {
        "registration": "B-2485",
        "icao_hex": "780C9E",
        "aircraft_icao": "B748",
        "aircraft_name": "波音 747-8I",
        "airline_iata": "CA",
        "cabin_layout": "F12 C54 W66 Y233 (经典双层机头头等+上层公务舱)",
        "has_wifi": 1,
        "age_years": 12.0,
        "livery_name": "",
        "is_special_livery": 0,
        "notes": "空中女王 747-8 洲际客机，中国大陆唯一运营 747-8 客机的航司，常在京沪/京穗快线练兵打卡。",
    },
    {
        "registration": "B-2486",
        "icao_hex": "780C9F",
        "aircraft_icao": "B748",
        "aircraft_name": "波音 747-8I",
        "airline_iata": "CA",
        "cabin_layout": "F12 C54 W66 Y233 (双层上舱 2-2 平躺)",
        "has_wifi": 1,
        "age_years": 11.8,
        "livery_name": "",
        "is_special_livery": 0,
        "notes": "飞友打卡 747 上层客舱的经典热门机号。",
    },
    {
        "registration": "B-308E",
        "icao_hex": "78161E",
        "aircraft_icao": "A359",
        "aircraft_name": "空客 A350-900",
        "airline_iata": "CA",
        "cabin_layout": "C32 W24 Y256 (1-2-1 反鱼骨平躺)",
        "has_wifi": 1,
        "age_years": 7.0,
        "livery_name": "",
        "is_special_livery": 0,
        "notes": "国航主力 A350-900，配备大屏娱乐系统与反鱼骨平躺公务舱。",
    },
    {
        "registration": "B-2006",
        "icao_hex": "780CB2",
        "aircraft_icao": "B77W",
        "aircraft_name": "波音 777-300ER",
        "airline_iata": "CA",
        "cabin_layout": "F8 C42 Y261 (2-2-2 经典大通铺公务舱)",
        "has_wifi": 1,
        "age_years": 12.2,
        "livery_name": "爱 China 彩绘 (红色丝带)",
        "is_special_livery": 1,
        "notes": "国航标志性“爱 China”红丝带彩绘 777-300ER。",
    },
    {
        "registration": "B-5947",
        "icao_hex": "780C32",
        "aircraft_icao": "A333",
        "aircraft_name": "空客 A330-300",
        "airline_iata": "CA",
        "cabin_layout": "C30 W16 Y255 (2-2-2 经典平躺)",
        "has_wifi": 0,
        "age_years": 11.6,
        "livery_name": "",
        "is_special_livery": 0,
        "notes": "国航周末/低谷期常见替代宽体。",
    },
    # --- Juneyao, Sichuan, Hainan, China Southern ---
    {
        "registration": "B-209R",
        "icao_hex": "7815A8",
        "aircraft_icao": "B789",
        "aircraft_name": "波音 787-9",
        "airline_iata": "HO",
        "cabin_layout": "C29 Y295 (1-2-1 汤普森 Vantage XL 平躺)",
        "has_wifi": 1,
        "age_years": 7.6,
        "livery_name": "绚彩花瓣彩绘",
        "is_special_livery": 1,
        "notes": "吉祥航空颜值极高的 787 彩绘机，客舱氛围灯与选座口碑俱佳。",
    },
    {
        "registration": "B-1115",
        "icao_hex": "7813F2",
        "aircraft_icao": "B789",
        "aircraft_name": "波音 787-9",
        "airline_iata": "HO",
        "cabin_layout": "C29 Y295 (1-2-1 全平躺公务舱)",
        "has_wifi": 1,
        "age_years": 8.1,
        "livery_name": "梦旅生花彩绘",
        "is_special_livery": 1,
        "notes": "吉祥首架 787-9“梦旅生花”，高频执飞京沪及沪蓉/欧洲航线。",
    },
    {
        "registration": "B-301D",
        "icao_hex": "781446",
        "aircraft_icao": "A359",
        "aircraft_name": "空客 A350-900",
        "airline_iata": "3U",
        "cabin_layout": "C28 Y303 (1-2-1 反鱼骨平躺)",
        "has_wifi": 1,
        "age_years": 8.3,
        "livery_name": "川航大熊猫彩绘 (首架熊猫墨镜)",
        "is_special_livery": 1,
        "notes": "国内人气 TOP 级彩绘机，川航 A350 熊猫主题涂装，配川味餐食体验绝佳。",
    },
    {
        "registration": "B-306N",
        "icao_hex": "7815C9",
        "aircraft_icao": "A359",
        "aircraft_name": "空客 A350-900",
        "airline_iata": "3U",
        "cabin_layout": "C28 Y303 (1-2-1 反鱼骨平躺)",
        "has_wifi": 1,
        "age_years": 7.2,
        "livery_name": "川航大熊猫彩绘 (三代熊猫)",
        "is_special_livery": 1,
        "notes": "川航成都—北京双流快线明星机。",
    },
    {
        "registration": "B-1540",
        "icao_hex": "7811AB",
        "aircraft_icao": "B789",
        "aircraft_name": "波音 787-9",
        "airline_iata": "HU",
        "cabin_layout": "C30 Y262 (1-2-1 反鱼骨平躺)",
        "has_wifi": 1,
        "age_years": 8.9,
        "livery_name": "海南自由贸易港 · 曾绘功夫熊猫",
        "is_special_livery": 1,
        "notes": "历史涂装对照 https://www.jetphotos.com/photo/9932342",
    },
    {
        "registration": "B-308T",
        "icao_hex": "7816A4",
        "aircraft_icao": "A359",
        "aircraft_name": "空客 A350-900",
        "airline_iata": "CZ",
        "cabin_layout": "C28 W24 Y262 (1-2-1 交错平躺)",
        "has_wifi": 1,
        "age_years": 7.4,
        "livery_name": "",
        "is_special_livery": 0,
        "notes": "南航广州—北京大兴主力宽体。",
    },
    {
        "registration": "B-1242",
        "icao_hex": "78137C",
        "aircraft_icao": "B789",
        "aircraft_name": "波音 787-9",
        "airline_iata": "CZ",
        "cabin_layout": "C28 W28 Y220 (1-2-1 平躺)",
        "has_wifi": 1,
        "age_years": 8.4,
        "livery_name": "",
        "is_special_livery": 0,
        "notes": "南航 787-9 三舱梦想客机。",
    },
    {
        "registration": "B-325L",
        "icao_hex": "781D03",
        "aircraft_icao": "A21N",
        "aircraft_name": "空客 A321neo",
        "airline_iata": "CZ",
        "cabin_layout": "C12 W24 Y164 (窄体三舱)",
        "has_wifi": 1,
        "age_years": 4.1,
        "livery_name": "",
        "is_special_livery": 0,
        "notes": "淡季/换季期间用于替代宽体机的窄体运力。",
    },
    # --- International Flagships ---
    {
        "registration": "A6-EUX",
        "icao_hex": "89643D",
        "aircraft_icao": "A388",
        "aircraft_name": "空客 A380-800",
        "airline_iata": "EK",
        "cabin_layout": "F14 C76 W56 Y338 (带空中淋浴与机上酒吧)",
        "has_wifi": 1,
        "age_years": 8.8,
        "livery_name": "",
        "is_special_livery": 0,
        "notes": "阿联酋航空四舱新改装 A380，上海浦东—迪拜招牌巨无霸。",
    },
    {
        "registration": "A6-EVS",
        "icao_hex": "896505",
        "aircraft_icao": "A388",
        "aircraft_name": "空客 A380-800",
        "airline_iata": "EK",
        "cabin_layout": "F14 C76 W56 Y338 (含高级经济舱)",
        "has_wifi": 1,
        "age_years": 5.0,
        "livery_name": "阿联酋航空最后一架交付 A380",
        "is_special_livery": 1,
        "notes": "全球最后一架出厂交付的空客 A380 (MSN 272)，极具收藏意义。",
    },
    {
        "registration": "9V-SMU",
        "icao_hex": "76CD75",
        "aircraft_icao": "A359",
        "aircraft_name": "空客 A350-900",
        "airline_iata": "SQ",
        "cabin_layout": "C42 W24 Y187 (1-2-1 长途版宽大公务舱)",
        "has_wifi": 1,
        "age_years": 8.2,
        "livery_name": "",
        "is_special_livery": 0,
        "notes": "新航远程版 A350-900，全舱免费无限 Wi-Fi（KrisFlyer 会员）。",
    },
    {
        "registration": "D-ABYA",
        "icao_hex": "3C4B21",
        "aircraft_icao": "B748",
        "aircraft_name": "波音 747-8I",
        "airline_iata": "LH",
        "cabin_layout": "F8 C80 W32 Y244 (经典双层四发)",
        "has_wifi": 1,
        "age_years": 14.5,
        "livery_name": "",
        "is_special_livery": 0,
        "notes": "汉莎全球首架投入商业运营的波音 747-8 客机。",
    },
]

DEFAULT_WATCHLIST: list[dict[str, Any]] = [
    {"watch_type": "flight", "target_value": "MU9191", "callsign_override": "CES9191", "label": "东航 C919 沪蓉经典线"},
    {"watch_type": "flight", "target_value": "MU5101", "callsign_override": "CES5101", "label": "东航京沪早班 A350 快线"},
    {"watch_type": "flight", "target_value": "CA1501", "callsign_override": "CCA1501", "label": "国航京沪 747-8/A350 旗舰"},
    {"watch_type": "registration", "target_value": "B-919A", "callsign_override": "", "label": "全球首架 C919 (B-919A)"},
    {"watch_type": "registration", "target_value": "B-301D", "callsign_override": "", "label": "川航大熊猫彩绘 A350"},
    {"watch_type": "registration", "target_value": "B-2002", "callsign_override": "", "label": "东航进博号彩绘 777-300ER"},
]


def _generate_demo_flights(days: int = 45) -> list[dict[str, Any]]:
    """Deterministic pattern-rich demo flights covering the last N days up to yesterday."""
    today = date.today()
    records: list[dict[str, Any]] = []

    for offset in range(1, days + 1):
        d = today - timedelta(days=offset)
        ds = d.isoformat()
        wd = d.weekday()  # 0=Mon ... 6=Sun

        # 1. MU5101 SHA -> PEK: Super steady A359 widebody shuttle + occasional B-2002 CIIE 77W livery
        if offset % 9 == 0:
            ac, reg = "B77W", "B-2002"
        else:
            ac = "A359"
            reg = ["B-304D", "B-305X", "B-323H"][offset % 3]
        records.append({
            "flight_no": "MU5101", "flight_date": ds, "origin": "SHA", "destination": "PEK",
            "scheduled_aircraft": "A359", "actual_aircraft": ac, "registration": reg,
            "dep_time_sched": "07:00", "arr_time_sched": "09:20", "source": "demo",
        })

        # 2. HO1251 SHA -> PEK: Juneyao 787-9 with high special livery chance (B-209R / B-1115)
        if offset % 11 == 0:
            ac, reg = "A21N", "B-325L"  # occasional narrowbody swap
        else:
            ac = "B789"
            reg = "B-209R" if offset % 2 == 0 else "B-1115"
        records.append({
            "flight_no": "HO1251", "flight_date": ds, "origin": "SHA", "destination": "PEK",
            "scheduled_aircraft": "B789", "actual_aircraft": ac, "registration": reg,
            "dep_time_sched": "08:05", "arr_time_sched": "10:25", "source": "demo",
        })

        # 3. MU5103 SHA -> PEK: Mix of A333 (Disney livery) and A321 (moderate swap rate for route comparison)
        if wd in (0, 2, 4):
            ac, reg = "A333", "B-5976"
        elif offset % 5 == 0:
            ac, reg = "A321", "B-325L"
        else:
            ac, reg = "A333", "B-5976"
        records.append({
            "flight_no": "MU5103", "flight_date": ds, "origin": "SHA", "destination": "PEK",
            "scheduled_aircraft": "A333", "actual_aircraft": ac, "registration": reg,
            "dep_time_sched": "09:00", "arr_time_sched": "11:20", "source": "demo",
        })

        # 4. CA1502 SHA -> PEK: Air China return widebody (Mon-Fri B748/A359, Sat-Sun A333)
        if wd in (0, 2, 4):
            ac, reg = "B748", ("B-2485" if offset % 2 == 0 else "B-2486")
        elif wd in (1, 3):
            ac, reg = "A359", "B-308E"
        else:
            ac, reg = "A333", "B-5947"
        records.append({
            "flight_no": "CA1502", "flight_date": ds, "origin": "SHA", "destination": "PEK",
            "scheduled_aircraft": "A359" if wd < 5 else "A333", "actual_aircraft": ac, "registration": reg,
            "dep_time_sched": "11:55", "arr_time_sched": "14:15", "source": "demo",
        })

        # 5. CA1501 PEK -> SHA: Clear weekday pattern! Mon/Wed/Fri 747-8, Tue/Thu A359, Sat/Sun A333
        if wd in (0, 2, 4):
            ac, reg = "B748", ("B-2485" if offset % 2 == 0 else "B-2486")
            sched = "B748"
        elif wd in (1, 3):
            ac, reg = "A359", "B-308E"
            sched = "A359"
        else:
            ac, reg = "A333", "B-5947"
            sched = "A333"
        records.append({
            "flight_no": "CA1501", "flight_date": ds, "origin": "PEK", "destination": "SHA",
            "scheduled_aircraft": sched, "actual_aircraft": ac, "registration": reg,
            "dep_time_sched": "08:30", "arr_time_sched": "10:45", "source": "demo",
        })

        # 6. HU7601 PEK -> SHA: Hainan 787-9 (Kung Fu Panda livery)
        records.append({
            "flight_no": "HU7601", "flight_date": ds, "origin": "PEK", "destination": "SHA",
            "scheduled_aircraft": "B789", "actual_aircraft": "B789", "registration": "B-1540",
            "dep_time_sched": "09:15", "arr_time_sched": "11:30", "source": "demo",
        })

        # 7. CA1523 PEK -> SHA: Air China C919 flagship
        if offset % 10 == 0:
            ac, reg = "A321", "B-325L"
        else:
            ac, reg = "C919", "B-919X"
        records.append({
            "flight_no": "CA1523", "flight_date": ds, "origin": "PEK", "destination": "SHA",
            "scheduled_aircraft": "C919", "actual_aircraft": ac, "registration": reg,
            "dep_time_sched": "11:00", "arr_time_sched": "13:15", "source": "demo",
        })

        # 8. MU9191 SHA -> TFU: 100% pure C919 benchmark route
        reg_919 = ["B-919A", "B-919C", "B-919D"][offset % 3]
        records.append({
            "flight_no": "MU9191", "flight_date": ds, "origin": "SHA", "destination": "TFU",
            "scheduled_aircraft": "C919", "actual_aircraft": "C919", "registration": reg_919,
            "dep_time_sched": "08:20", "arr_time_sched": "11:25", "source": "demo",
        })

        # 9. CZ3539 CAN -> SHA: China Southern C919
        records.append({
            "flight_no": "CZ3539", "flight_date": ds, "origin": "CAN", "destination": "SHA",
            "scheduled_aircraft": "C919", "actual_aircraft": "C919", "registration": "B-919J",
            "dep_time_sched": "12:00", "arr_time_sched": "14:15", "source": "demo",
        })

        # 10. CZ3101 CAN -> PKX: Demonstrates RECENT CHANGE-POINT / EQUIPMENT SWAP ALERT!
        # Previously mostly A359 / B789, but in the most recent 6 days switched to A21N narrowbody!
        if offset <= 6:
            ac, reg = "A21N", "B-325L"
        elif offset % 3 == 0:
            ac, reg = "B789", "B-1242"
        else:
            ac, reg = "A359", "B-308T"
        records.append({
            "flight_no": "CZ3101", "flight_date": ds, "origin": "CAN", "destination": "PKX",
            "scheduled_aircraft": "A359", "actual_aircraft": ac, "registration": reg,
            "dep_time_sched": "08:00", "arr_time_sched": "11:05", "source": "demo",
        })

        # 11. CA1301 PEK -> CAN: Air China Love China 77W + A359 + 748
        if offset % 4 == 0:
            ac, reg = "B77W", "B-2006"
        elif offset % 5 == 0:
            ac, reg = "B748", "B-2485"
        else:
            ac, reg = "A359", "B-308E"
        records.append({
            "flight_no": "CA1301", "flight_date": ds, "origin": "PEK", "destination": "CAN",
            "scheduled_aircraft": "A359", "actual_aircraft": ac, "registration": reg,
            "dep_time_sched": "07:30", "arr_time_sched": "10:50", "source": "demo",
        })

        # 12. 3U8881 CTU -> PEK: Sichuan Airlines Panda A350!
        reg_3u = "B-301D" if offset % 2 == 0 else "B-306N"
        records.append({
            "flight_no": "3U8881", "flight_date": ds, "origin": "CTU", "destination": "PEK",
            "scheduled_aircraft": "A359", "actual_aircraft": "A359", "registration": reg_3u,
            "dep_time_sched": "08:00", "arr_time_sched": "10:45", "source": "demo",
        })

        # 13. EK303 PVG -> DXB: Emirates A380 100%
        reg_ek = "A6-EVS" if offset % 5 == 0 else "A6-EUX"
        records.append({
            "flight_no": "EK303", "flight_date": ds, "origin": "PVG", "destination": "DXB",
            "scheduled_aircraft": "A388", "actual_aircraft": "A388", "registration": reg_ek,
            "dep_time_sched": "00:05", "arr_time_sched": "05:35", "source": "demo",
        })

        # 14. SQ831 PVG -> SIN: Singapore Airlines A359
        records.append({
            "flight_no": "SQ831", "flight_date": ds, "origin": "PVG", "destination": "SIN",
            "scheduled_aircraft": "A359", "actual_aircraft": "A359", "registration": "9V-SMU",
            "dep_time_sched": "14:35", "arr_time_sched": "20:05", "source": "demo",
        })

        # 15. LH729 PVG -> FRA: Lufthansa 747-8I (Tue/Thu/Sat/Sun)
        if wd in (1, 3, 5, 6):
            records.append({
                "flight_no": "LH729", "flight_date": ds, "origin": "PVG", "destination": "FRA",
                "scheduled_aircraft": "B748", "actual_aircraft": "B748", "registration": "D-ABYA",
                "dep_time_sched": "13:15", "arr_time_sched": "19:20", "source": "demo",
            })

    return records


def seed_initial_data(
    db_path: Path = DB_PATH,
    force_demo_flights: bool = False,
    seed_demo_if_empty: bool = False,
) -> dict[str, int]:
    """Populate real aircraft fleet reference & default watchlist.

    Demo flights are NO LONGER auto-seeded unless explicitly requested via force_demo_flights=True
    or seed_demo_if_empty=True, keeping the database 100% real data by default.
    """
    inserted_flights = 0
    fleet_count = 0
    watch_count = 0

    with get_conn(db_path) as conn:
        # Retire only the old built-in label. Do not rewrite observed flights or watch targets.
        conn.execute("UPDATE aircraft_fleet SET livery_name='' WHERE registration='B-2001' "
                     "AND livery_name='进博号彩绘 (CIIE 主题)'")
        conn.execute("UPDATE watchlist SET label='东航 777-300ER' WHERE target_value='B-2001' "
                     "AND watch_type='registration' AND label='东航进博号彩绘 777-300ER'")
        for item in FLEET_REFERENCE:
            upsert_aircraft_fleet(conn, item)
            fleet_count += 1

        existing_watch = conn.execute("SELECT COUNT(*) FROM watchlist").fetchone()[0]
        if existing_watch == 0:
            now = now_iso()
            for w in DEFAULT_WATCHLIST:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO watchlist (watch_type, target_value, callsign_override, label, enabled, created_at)
                    VALUES (?, ?, ?, ?, 1, ?)
                    """,
                    (w["watch_type"], w["target_value"], w["callsign_override"], w["label"], now),
                )
                watch_count += 1

        existing_flights = conn.execute("SELECT COUNT(*) FROM flight_records").fetchone()[0]
        if force_demo_flights or (seed_demo_if_empty and existing_flights == 0):
            for rec in _generate_demo_flights(days=30):
                res = upsert_flight_record(conn, rec)
                if res in ("inserted", "updated"):
                    inserted_flights += 1

    return {
        "fleet_upserted": fleet_count,
        "watchlist_seeded": watch_count,
        "demo_flights_seeded": inserted_flights,
    }
