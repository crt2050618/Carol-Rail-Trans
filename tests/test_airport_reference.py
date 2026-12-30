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


def test_obsolete_airfields_do_not_compete_with_active_runways(tmp_path):
    path = tmp_path / "airports.csv"
    path.write_text("ICAO,IATA,Latitude,Longitude,AltitudeFeet\n"
                    "KGSW,GSW,32.830810,-97.049189,568\n"
                    "CYCV,YCV,45.516701,-73.716698,120\n"
                    "KDFW,DFW,32.896801,-97.038002,607\n"
                    "CYUL,YUL,45.467837,-73.742294,118\n"
                    "HEAX,ALY,31.183901,29.9489,-6\n"
                    "HEAX,HBE,30.93249,29.696437,171\n"
                    "FEFL,BEM,5.267,17.632999,2231\n", encoding="utf-8")
    names, positions = _airport_index(path, 0)
    assert set(positions) == {"DFW", "YUL", "HBE"}
    assert names == {"KDFW": "DFW", "CYUL": "YUL", "HEAX": "HBE"}
    grid = TerminalIndex(positions)
    assert grid.near([0, 32.875, -97.04, 750]) == "DFW"
    assert grid.near([0, 45.482, -73.735, 280]) == "YUL"
    assert grid.near([0, 32.83081, -97.049189, 600]) is None


def test_relocated_airports_keep_the_code_at_the_active_site_only(tmp_path):
    from backend.aviation_ref import get_airport_info

    path = tmp_path / "airports.csv"
    header = "ICAO,IATA,Latitude,Longitude,AltitudeFeet\n"
    rows = ("RPVT,TAG,9.66408,123.852997,38\n"
            "RPML,CGY,8.415620,124.611,601\n"
            "RPMY,,8.14166,125.116997,2051\n")
    path.write_text(header + rows, encoding="utf-8")
    names, positions = _airport_index(path, 0)
    assert names == {"RPML": "CGY", "RPMY": "CGY", "RPVT": "TAG", "RPSP": "TAG"}
    assert positions == {"CGY": (8.612203, 124.456496, 190), "TAG": (9.573045, 123.770143, 42)}
    assert get_airport_info("TAG")["icao"] == "RPSP"
    assert get_airport_info("CGY")["icao"] == "RPMY"
    grid = TerminalIndex(positions)
    assert grid.near([0, 9.573, 123.771, 180]) == "TAG"
    assert grid.near([0, 8.41562, 124.611, 720]) is None

    fresh = "RPSP,TAG,9.571,123.770,44\nRPMY,CGY,8.613,124.457,191\n"
    for index, combined in enumerate((fresh + rows, rows + fresh), start=1):
        path.write_text(header + combined, encoding="utf-8")
        _, result = _airport_index(path, index)
        assert result == {"CGY": (8.613, 124.457, 191), "TAG": (9.571, 123.770, 44)}


def test_an_updated_or_reassigned_airport_is_preserved(tmp_path):
    path = tmp_path / "airports.csv"
    path.write_text("ICAO,IATA,Latitude,Longitude,AltitudeFeet\n"
                    "KGSW,GSW,31,-96,480\n"
                    "GMMD,BEM,32.401895,-6.315905,1694\n"
                    "FEFL,BEM,5.267,17.632999,2231\n"
                    "LLET,ETH,29.5613,34.960098,42\n"
                    "LLER,ETM,29.723694,35.011417,240\n", encoding="utf-8")
    names, positions = _airport_index(path, 0)
    assert set(positions) == {"GSW", "BEM", "ETM"}
    assert "LLET" not in names and "FEFL" not in names
    assert positions["BEM"] == (32.401895, -6.315905, 1694)
    assert positions["GSW"] == (31, -96, 480)
