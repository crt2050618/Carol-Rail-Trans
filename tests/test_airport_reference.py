"""Only patch previously verified positions. Never change a flight itinerary."""
from backend.airport_reference import airport_position, _HEIGHTS, _POSITIONS
from backend.flight_legs import distance
from backend.services.providers import _airport_index
from archive_terminal import TerminalIndex


def test_known_bad_coordinates_require_the_same_codes_and_original_value(tmp_path):
    header = "ICAO,IATA,Latitude,Longitude,AltitudeFeet\n"
    rows = ("ZWRQ,RQA,88.008333,38.974722,2920\n"
            "ZBEN,EJN,42.012500,42.012500,3068\n"
            "ZLXN,XNN,36.5275,102.043,0\n"
            "ZULS,LXA,29.2978,90.911903,13136\n")
    path = tmp_path / "airports.csv"
    path.write_text(header + rows, encoding="utf-8")
    names, positions = _airport_index(path, 0)
    assert names == {"ZWRQ": "RQA", "ZBEN": "EJN", "ZLXN": "XNN", "ZULS": "LXA"}
    assert positions["RQA"] == (38.974722, 88.008333, 2920)
    assert positions["EJN"][1] > 100
    assert positions["XNN"][2] == 7119 and positions["LXA"][2] == 11713
    assert path.read_text(encoding="utf-8") == header + rows
    assert TerminalIndex(positions).near([0, 38.9747, 88.0083, 4100]) == "RQA"
    assert TerminalIndex(positions).near([0, 36.528, 102.04, 7500]) == "XNN"


def test_corrected_upstream_values_win_independently():
    assert airport_position("ZWRQ", "RQA", 38.98, 88.01, 2950) == (38.98, 88.01, 2950)
    assert airport_position("ZULS", "LXA", 29.30, 90.91, 11714) == (29.30, 90.91, 11714)
    for (icao, iata), (old, new) in _POSITIONS.items():
        assert distance(old, new) > 6
        assert airport_position(icao, iata, *old, -1) == (*new, -1)
        assert airport_position("XXXX", iata, *old, -1) == (*old, -1)
        assert airport_position(icao, "XXX", *old, -1) == (*old, -1)
        assert -90 <= new[0] <= 90 and -180 <= new[1] <= 180
    for (icao, iata), (old, new) in _HEIGHTS.items():
        assert airport_position(icao, iata, 0, 0, old) == (0, 0, new)
        assert airport_position(icao, iata, 0, 0, new) == (0, 0, new)
        assert 0 < new < 16000
