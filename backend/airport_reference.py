"""Narrow reference fixes for geometrical flight matching, never for navigation.

Checked 2026-12-30 against OurAirports (public domain, https://ourairports.com/data/).
For a position require matching ICAO and IATA plus a corroborating runway centre
or second airport reference. Only patch the exact stale tuple in the VRS feed.
Keep upstream changes to coordinates and elevation independent. No network fetch.
"""

# (ICAO, IATA) -> (published lat/lon, corrected lat/lon), decimal degrees
_POSITIONS = {
    ("DIBK", "BYK"): ((7.738889, 5.073611), (7.7388, -5.07367)),
    ("DISP", "SPY"): ((-6.661111, 4.746667), (4.74672, -6.66082)),
    ("ESOH", "HFS"): ((13.578908, 60.020064), (60.0201, 13.5789)),
    ("ESST", "TYF"): ((12.991269, 60.157622), (60.1576, 12.9913)),
    ("FLSK", "NLA"): ((-12.9981, 28.6649), (-12.96513, 28.515624)),
    ("FNBJ", "NBJ"): ((9.034678, 13.507194), (-9.050734, 13.499078)),
    ("GMAZ", "OZG"): ((30.320299, -5.86667), (30.265788, -5.860808)),
    ("GQNO", "NKC"): ((18.0982, -15.9485), (18.31, -15.969722)),
    ("HAHU", "HUE"): ((14.25, 36.583), (13.83012, 36.88237)),
    ("HALA", "AWA"): ((7.067, 38.5), (7.100611, 38.396455)),
    ("NTTM", "MOZ"): ((-17.666667, -149.416667), (-17.48979, -149.761777)),
    ("OIAD", "DEF"): ((48.397639, 32.434444), (32.434399, 48.397598)),
    ("PAMB", "KMO"): ((58.9902, -159.050003), (58.932056, -158.901886)),
    ("ROIG", "ISG"): ((24.3445, 124.186996), (24.396389, 124.245)),
    ("RPVB", "BCD"): ((10.642511, 122.929617), (10.776237, 123.018879)),
    ("SSKW", "OAL"): ((-11.493611, -61.175556), (-11.496, -61.4508)),
    ("UTAV", "CRZ"): ((39.083302, 63.6133), (38.930662, 63.563982)),
    ("VAGD", "GDB"): ((21.522, 80.01), (21.526817, 80.290347)),
    ("VAKP", "KLH"): ((74.289444, 16.664722), (16.6647, 74.289398)),
    ("VRQM", "RUL"): ((21.2, 73.511111), (0.338085, 73.512869)),
    ("VTCN", "NNT"): ((-17.75327, 177.45161), (18.807899475097656, 100.78299713134766)),
    ("VTPO", "THS"): ((17.0058, 99.8264), (17.238000869750977, 99.81819915771484)),
    ("VTUW", "KOP"): ((17.4, 104.75), (17.383801, 104.642998)),
    ("VVPQ", "PQC"): ((10.227, 103.967003), (10.169783, 103.99353)),
    ("WAJO", "OKL"): ((-5.09106, 140.610001), (-4.9071, 140.6277)),
    ("WALJ", "DTD"): ((0.626, 116.6006), (0.807028, 114.529052)),
    ("WASS", "SOQ"): ((-0.926358, 131.121002), (-0.894, 131.287)),
    ("WATL", "LKA"): ((-8.34666, 122.981003), (-8.274424, 123.002)),
    ("WAWD", "WNI"): ((-5.316667, 123.583333), (-5.292123, 123.636233)),
    ("WITC", "MEQ"): ((4.25, 96.217003), (4.040998, 96.253312)),
    ("ZBAR", "RHT"): ((39.226111, 101.441389), (39.225, 101.546)),
    ("ZBCF", "CIF"): ((42.235, 118.908), (42.159723, 118.840971)),
    ("ZBEN", "EJN"): ((42.0125, 42.0125), (42.0155, 101.0005)),
    ("ZBSG", "SZH"): ((39.47472, 112.59694), (39.273241, 112.691552)),
    ("ZBUL", "HLH"): ((46.133333, 122.8), (46.195333, 122.008333)),
    ("ZGWZ", "WUZ"): ((23.456699, 111.248001), (23.40316, 111.09331)),
    ("ZGZJ", "ZHA"): ((21.2144, 110.358), (21.481667, 110.590278)),
    ("ZHJZ", "SHS"): ((30.322222, 112.279444), (30.29281, 112.44854)),
    ("ZHYC", "YIH"): ((30.671, 111.441), (30.554132, 111.482563)),
    ("ZLAK", "AKA"): ((32.707378, 108.93575), (32.75696, 108.87338)),
    ("ZLDH", "DNH"): ((40.094, 94.4818), (40.161953, 94.812827)),
    ("ZLIC", "INC"): ((38.481944, 106.009167), (38.322758, 106.393214)),
    ("ZLYA", "ENY"): ((36.6369, 109.554), (36.479413, 109.464083)),
    ("ZLYL", "UYN"): ((38.2692, 109.731), (38.35971, 109.590927)),
    ("ZPLJ", "LJG"): ((26.883333, 100.23333), (26.677483, 100.244944)),
    ("ZSBA", "BFY"): ((32.847733, 117.320244), (33.166292, 117.058344)),
    ("ZSCG", "CZX"): ((31.941667, 119.711667), (31.920485, 119.77546)),
    ("ZSDY", "DOY"): ((37.2716, 118.2819), (37.50137, 118.789863)),
    ("ZSGZ", "KOW"): ((25.8258, 114.912003), (25.853333, 114.778889)),
    ("ZSJJ", "JIU"): ((29.733, 115.983), (29.476944, 115.801111)),
    ("ZSLG", "LYG"): ((34.55, 119.25), (34.41406, 119.17899)),
    ("ZSQD", "TAO"): ((36.266102, 120.374001), (36.361953, 120.088171)),
    ("ZSXZ", "XUZ"): ((34.16, 117.11), (34.059056, 117.555278)),
    ("ZSYN", "YNZ"): ((33.3856, 120.125), (33.428317, 120.20545)),
    ("ZSYT", "YNT"): ((37.401699, 121.372002), (37.659724, 120.978124)),
    ("ZUDX", "DAX"): ((31.3, 107.5), (31.1302, 107.4295)),
    ("ZULZ", "LZO"): ((28.8522, 105.393), (29.030357, 105.468407)),
    ("ZUNC", "NAO"): ((30.754, 106.062), (30.798104, 106.16415)),
    ("ZUYB", "YBP"): ((28.800556, 104.545), (28.858431, 104.526157)),
    ("ZUZY", "ZYI"): ((27.5895, 107.0007), (27.810723, 107.247189)),
    ("ZWCM", "IQM"): ((38.149399, 85.532799), (38.234516, 85.465462)),
    ("ZWKC", "KCA"): ((41.718102, 82.9869), (41.677856, 82.872917)),
    ("ZWKL", "KRL"): ((41.6978, 86.1289), (41.614979, 86.140817)),
    ("ZWRQ", "RQA"): ((88.008333, 38.974722), (38.974722, 88.008333)),
    ("ZWTS", "TWC"): ((39.880556, 78.99), (39.886663, 79.233408)),
    ("ZYDQ", "DQA"): ((46.587222, 125.228333), (46.750883, 125.138642)),
    ("ZYJZ", "JNZ"): ((41.1014, 121.062), (40.936032, 121.277114)),
    ("ZYTN", "TNH"): ((42.253889, 125.703333), (42.048435, 125.733963)),
}

# Feet above sea level. Only corroborated values, no blanket unit conversions.
# High plateau cross-checks include CAAC (Lhasa 3570 m) and SkyVector (ZULS and ZPLJ).
# https://www.caac.gov.cn/ZTZL/RDZT/XJSYY/201511/P020151126413569651867.pdf
# https://skyvector.com/airport/ZPLJ/Lijiang-Sanyi-Airport
_HEIGHTS = {
    ("DISP", "SPY"): (5906, 26),
    ("LTBZ", "KZR"): (0, 3327),
    ("OIAD", "DEF"): (1640, 474),
    ("SCPQ", "MHC"): (0, 528),
    ("UWSG", "GSV"): (4481, 103),
    ("VEJR", "JGB"): (555, 1822),
    ("ZBCF", "CIF"): (0, 2018),
    ("ZBMZ", "NZH"): (0, 2231),
    ("ZGCZ", "HCZ"): (0, 1071),
    ("ZLXN", "XNN"): (0, 7119),
    ("ZLZW", "ZHY"): (8202, 4088),
    ("ZPDQ", "DIG"): (0, 10761),
    ("ZPLJ", "LJG"): (7923, 7359),
    ("ZULS", "LXA"): (13136, 11713),
    ("ZUMY", "MIG"): (0, 1690),
    ("ZUNC", "NAO"): (0, 1145),
    ("ZUWL", "CQW"): (0, 5730),
    ("ZUZH", "PZI"): (9186, 6483),
    ("ZWAK", "AKU"): (0, 3816),
    ("ZWKL", "KRL"): (0, 3041),
    ("ZWYN", "YIN"): (0, 2185),
    ("ZWYT", "YTW"): (3281, 4731),
    ("ZYDQ", "DQA"): (0, 496),
}


# Match the exact legacy location too. Codes can be reassigned, as with HEAX,
# and both old and new rows can appear in a single upstream revision.
_INACTIVE = {
    ("KGSW", "GSW"): (32.830810, -97.049189),  # former Amon Carter Field, near DFW
    ("CYCV", "YCV"): (45.516701, -73.716698),  # Cartierville, near YUL
    ("EDDT", "TXL"): (52.559700, 13.287700),
    ("VDSR", "REP"): (13.410700, 103.813004),
    ("RPLP", "LGP"): (13.157500, 123.735000),
    ("LLSD", "SDV"): (32.114700, 34.782200),
    ("LLET", "ETH"): (29.561300, 34.960098),
    ("HEAX", "ALY"): (31.183901, 29.948900),  # El Nouzha, not Borg El Arab
    ("FEFL", "BEM"): (5.267000, 17.632999),   # BEM now identifies GMMD in Morocco
    ("RPMY", ""): (8.141660, 125.116997),    # Malaybalay, not Laguindingan
}

# TAG and CGY retained their IATA codes. The old ICAO codes still appear in
# VRS itineraries. Use the airport serving today's flights only as a fallback
# if that exact stale position is present and no updated position was supplied.
# https://ourairports.com/airports/RPSP/ and https://ourairports.com/airports/RPMY/
_RELOCATED = {
    ("RPVT", "TAG"): ((9.664080, 123.852997), "RPSP", (9.573045, 123.770143, 42)),
    ("RPML", "CGY"): ((8.415620, 124.611000), "RPMY", (8.612203, 124.456496, 190)),
}


def index_airport(aliases, positions, icao, iata, lat, lon, elevation):
    """Ignore known obsolete fixes without guessing replacement routes."""
    key = icao, iata
    if _INACTIVE.get(key) == (lat, lon):
        return
    if icao and iata:
        aliases[icao] = iata
    moved = _RELOCATED.get(key)
    if moved and moved[0] == (lat, lon):
        aliases.setdefault(moved[1], iata)
        positions.setdefault(iata, moved[2])
    else:
        positions[iata or icao] = airport_position(icao, iata, lat, lon, elevation)


def airport_position(icao, iata, lat, lon, elevation):
    key = icao, iata
    point = _POSITIONS.get(key)
    if point and point[0] == (lat, lon):
        lat, lon = point[1]
    height = _HEIGHTS.get(key)
    if height and height[0] == elevation:
        elevation = height[1]
    return lat, lon, elevation
