from datetime import datetime, timedelta

import archive_regional as regional
from archive_collect import BJT, VrsBulkRouteIndex
from backend.aviation_ref import normalize_aircraft_code
from backend.flight_legs import PENDING, visible_rows


DAY = "2026-12-28"
AT = datetime.fromisoformat(DAY).replace(hour=12,tzinfo=BJT)


def index():
    ref = VrsBulkRouteIndex()
    ref.positions = {"BAV":(0.,0.,10.), "XIL":(0.,2.,10.), "TNA":(2.,2.,10.)}
    ref.routes = {"HXA2613": ("BAV","XIL","TNA"), "PDT300":("BAV","XIL")}
    return ref


def fix(t, lon, lat=0, heading=90, cs="HXA2613", nic=8):
    return [t,lat,lon,19000,300,heading,0,0,dict(type="adsb_icao",nic=nic,flight=cs)]


def hits(points, ref=None, domestic=True, wrong=False):
    r = ref or index()
    hx, reg = ("780001","B-1234") if domestic else ("A345AC","N12345")
    data = dict(icao=hx,r=reg,t="CRJ9",timestamp=AT.timestamp(),trace=points)
    airports = set(r.positions) if domestic else {"LXA"}
    return list(regional.trace_rows(data,r,airports,{hx:(reg,"E145" if wrong else "CRJ9")}))


def test_padded_callsigns_require_two_matching_fixes_and_never_collapse_a_stop():
    points = [fix(60, .9, cs="PDT0300"), fix(165, 1.05, cs="PDT0300")]
    ref = index()
    row, = hits(points, ref, domestic=False)
    assert (row["flight_no"], row["callsign"], row["route_evidence"]) == ("PT300", "PDT0300", "padded_callsign")
    adjacent = dict(row, callsign="PDT300", captured_at=(AT - timedelta(hours=4)).isoformat())
    assert not regional.append_verified([], [row], DAY, [adjacent])
    conflict = dict(row, flight_no="PT555")
    assert regional.append_verified([conflict], [row], DAY) == [conflict]
    assert not hits(points[:1], ref, domestic=False)
    assert not hits(points, ref, domestic=False, wrong=True)
    assert not hits(points, ref, domestic=True)
    ref.routes["PDT300"] = ("BAV", "TNA", "XIL")
    assert not hits(points, ref, domestic=False)
    ref.routes["PDT300"] = ("BAV", "XIL")
    ref.routes["PDT0300"] = ()
    assert not hits(points, ref, domestic=False)


def test_distinct_segment_only_and_evidence_per_leg():
    first = [fix(60,.9),fix(165,1.05)]
    second = [fix(4200,2,.9,0),fix(4305,2,1.05,0)]
    row, = hits(first)
    assert (row["flight_no"],row["origin"],row["destination"]) == ("G52613","BAV","XIL")
    assert row["source"]=="adsb_trace" and row["status"]=="observed" and "arr_time_actual" not in row
    assert [r["origin"] for r in hits(first+second)] == ["BAV","XIL"]
    assert not hits(first+[fix(180,2,.9,0),fix(285,2,1.05,0)])
    assert not hits(first,wrong=True)
    for end in [fix(70,1.05),fix(270,1.05),fix(165,.9),fix(165,.75),fix(165,1.05,heading=270),
                fix(165,1.05,cs="HXA2614"),fix(165,1.05,nic=1)]:
        assert not hits([first[0],end])
    assert not hits([first[0],fix(90,1,cs="HXA2614"),first[1]])
    assert not hits([first[0],[85,0,1,"ground",0,0,0,0,None],first[1]])


def test_no_assumed_connection_when_nonstop_would_fit():
    ref = index()
    ref.positions["TNA"] = (0.,4.,20.)
    assert not hits([fix(60,.9),fix(165,1.05)],ref)
    ref.routes["HXA2613"] = ("BAV","XIL","BAV")
    assert not hits([fix(60,.9),fix(165,1.05)],ref)


def test_overseas_archive_requires_correct_registry_and_no_alternative_aircraft():
    points = [fix(60,.9,cs="PDT300"),fix(165,1.05,cs="PDT300")]
    row, = hits(points,domestic=False)
    assert row["capture_method"]=="archive_regional" and row["flight_no"]=="PT300"
    assert not hits(points,domestic=False,wrong=True)
    assert not hits(points)
    assert regional.regional_header(b'{"t": "SF34",')
    assert not regional.regional_header(b'{"t":"SF50",')
    assert normalize_aircraft_code("SF50") == "SF50"
    assert regional.append_verified([], [row], DAY) == [row]
    assert regional.append_verified([row],[row], DAY)==[row]
    other = dict(row,registration="N98765",icao_hex="A99999")
    assert not regional.append_verified([], [row,other,row], DAY)
    assert not regional.append_verified([], [row,dict(other,origin="CCC")], DAY)
    overnight = dict(row,captured_at=(AT-timedelta(hours=2)).isoformat())
    assert not regional.append_verified([], [row],DAY,[overnight])
    assert not regional.append_verified([], [row],"2026-12-29")


def test_no_overwrites_and_old_pending_observation_retained():
    row, = hits([fix(60,.9),fix(165,1.05)])
    original = dict(row,status="landed",destination="TNA",source="airline_3u")
    assert regional.append_verified([original], [row],DAY)==[original]
    old = dict(original,status=PENDING,source="adsb_fi")
    improved, = regional.append_verified([old],[row],DAY)
    assert improved["destination"] == "XIL" and improved["prior_observations"]==[old]
    assert regional.append_verified([improved],[row],DAY)==[improved]
    foreign = dict(row, registration="B-9876",icao_hex="781234")
    assert regional.append_verified([old],[foreign],DAY)==[old]


def test_international_stop_requires_independent_evidence_on_each_leg():
    ref = index()
    data = dict(icao="780001", r="B-1234", t="CRJ9", timestamp=AT.timestamp())
    first = [fix(60, .9), fix(165, 1.05)]
    second = [fix(4200, 2, .9, 0), fix(4305, 2, 1.05, 0)]

    def legs(trace, airports):
        return list(regional.trace_rows(dict(data, trace=trace), ref, airports, {"780001": ("B-1234","CRJ9")}))

    mainland = {"BAV", "XIL"}
    rows = legs(first + second, mainland)
    assert [r["capture_method"] for r in rows] == ["archive_segment", "archive_international"]
    assert legs(first, mainland) == rows[:1]
    assert legs(second, mainland) == rows[1:]
    assert not legs(first[:1]+second[:1], mainland)
    assert [r["capture_method"] for r in legs(second, set())] == ["archive_regional"]
    ref.routes["HXA2613"] = ("BAV", "XIL")
    assert not legs(first, mainland)
    assert legs(first, {"BAV"})[0]["capture_method"] == "archive_international"
    for cs, aircraft in (("CKK2613", "B77L"), ("AHK2613", "A332"), ("CAL2613", "B77L"),
                         ("EVA2613", "B77L"), ("CPA2613", "B748"), ("HYT2613", "B738")):
        ref.routes[cs] = ("BAV", "XIL")
        data.update(t=aircraft, trace=[fix(60, .9, cs=cs), fix(165, 1.05, cs=cs)])
        assert not list(regional.trace_rows(data, ref, set(), {"780001": ("B-1234", aircraft)}))


def test_archive_recovers_only_an_exact_unassigned_radar_match():
    row, = hits([fix(60, .9, cs="PDT300"), fix(165, 1.05, cs="PDT300")], domestic=False)
    old = dict(row, source="adsb_fi", origin="", destination="", status="active")
    del old["confirmed_at"], old["capture_method"]
    merged = regional.append_verified([old], [row], DAY)
    assert len(merged) == 2 and merged[0]["status"] == PENDING
    assert merged[0]["prior_observations"] == [old]
    new, = visible_rows(merged, DAY)
    assert new == dict(row, source="adsb_trace", resolved_unassigned=True)
    assert regional.append_verified(merged, [row], DAY) == merged
    for changes in (dict(registration="N54321"), dict(icao_hex=""), dict(actual_aircraft="E145"),
                    dict(callsign="PDT0300"), dict(source="manual_import"), dict(origin="BAV"),
                    dict(origin="BAV", destination="TNA"), dict(flight_date="2026-12-27")):
        original = [dict(old, **changes)]
        assert regional.append_verified(original, [row], DAY) == original
    assert regional.append_verified([old], [dict(row, confirmed_at="")], DAY) == [old]
    adjacent = dict(row, captured_at=(AT - timedelta(hours=2)).isoformat())
    assert regional.append_verified([old], [row], DAY, [adjacent]) == [old]
