"""Shared regional airport lookup, priority and movement matching."""
import re

from backend.aviation_ref import AIRPORTS, CN_AIRPORTS_PRIORITY, get_airport_info
from backend.regional_airports import REGIONAL_AIRPORTS
from backend.services.collector import is_china_related
from movement_feed import airport_names
from western_feed import WEST


def test_western_and_regional_airport_coverage():
    assert WEST <= CN_AIRPORTS_PRIORITY
    assert REGIONAL_AIRPORTS.keys() <= CN_AIRPORTS_PRIORITY
    assert {"HKG", "MFM", "TPE", "KHH"} <= CN_AIRPORTS_PRIORITY
    assert len({v[0] for v in AIRPORTS.values()}) == len(AIRPORTS)
    for code, (icao, name, city) in REGIONAL_AIRPORTS.items():
        assert re.fullmatch("[A-Z]{3}", code)
        assert re.fullmatch("Z[A-Z]{3}", icao)
        assert city and re.search("[一-鿿]", name)
        assert get_airport_info(code)["icao"] == icao
        assert is_china_related("", "", origin=code)
    assert not is_china_related("", "", "SFO", "LAX")


def test_exact_airport_names_and_ambiguous_cities():
    assert get_airport_info("acf")["name_zh"] == "阿拉尔塔里木"
    assert get_airport_info("acf")["icao"] == "ZWAL"
    names = airport_names(AIRPORTS)
    assert names["喀纳斯"] == "KJI"
    assert names["铜仁德江"] == "DEJ"
    assert names["铜仁凤凰"] == "TEN"
    assert names["且末玉都"] == "IQM"
    assert not {"北京", "上海", "成都"}.intersection(names)
