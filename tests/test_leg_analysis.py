"""Flight-number reuse, sample gates and local / Pages parity."""
import json
from datetime import timedelta

from backend.database import get_conn, init_db, upsert_flight_record
from backend.services.analytics import _today, analyze_flight_pattern, compare_route, score_leg
from build_pages import build_pages


def flight(age, model="A320", origin="HAK", destination="TSN", **extra):
    return dict(flight_no="3U6352", flight_date=(_today() - timedelta(days=age)).isoformat(),
                origin=origin, destination=destination, source="adsb_lol",
                actual_aircraft=model, **extra)


def insert(tmp_path, rows):
    db = tmp_path / "legs.db"
    init_db(db)
    with get_conn(db) as conn:
        for row in rows:
            upsert_flight_record(conn, row)
    return db


def test_same_number_separate_legs_and_inclusive_beijing_dates(tmp_path):
    rows = [flight(i) for i in (0, 1, 2, 3, 6, 7, -1)]
    rows += [flight(i, "A359", "INC", "TFU") for i in range(3)]
    db = insert(tmp_path, rows)
    main = analyze_flight_pattern("3U6352", days=7, db_path=db)
    assert [x["count"] for x in main["legs"]] == [5, 3]
    assert main["total_flights"] == main["sample_days"] == 5
    assert main["widebody_rate"] == 0 and main["dominant_ratio"] == 100
    assert main["stability_score"] is None and not main["stability_grade"]
    second = analyze_flight_pattern("3U6352", 7, False, db, "inc", "tfu")
    assert second["widebody_rate"] == 100 and second["total_flights"] == 3
    assert not analyze_flight_pattern("3U6352", 7, False, db, "HAK", "TFU")["found"]
    comparison = compare_route("INC", "TFU", days=7, db_path=db)
    assert comparison["flights"][0]["widebody_rate"] == 100
    assert comparison["flights"][0]["recommend_score"] is None
    assert not any(comparison[k] for k in ("best_widebody", "most_stable", "highest_risk"))


def test_unknown_does_not_count_as_narrowbody_or_swap(tmp_path):
    rows = [flight(0, "UNKNOWN", registration="B-1234", scheduled_aircraft="A320")]
    db = insert(tmp_path, rows)
    unknown = analyze_flight_pattern("3U6352", db_path=db)
    assert unknown["sample_days"] == 0 and unknown["widebody_rate"] is None
    assert unknown["registrations"][0]["percentage"] == 100
    assert unknown["swap_rate"] is None
    rows += [flight(i, "A359") for i in range(1, 7)]
    assert score_leg(rows + rows)["score"] is None
    db = insert(tmp_path, rows)
    result = analyze_flight_pattern("3U6352", db_path=db)
    assert result["sample_days"] == 6 and result["widebody_rate"] == 100
    assert result["stability_score"] is None and result["dominant_ratio"] == 100


def test_pages_reuses_sqlite_scoring_by_leg_and_window(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    rows = []
    for age in range(15):
        batch = [flight(age, "A320" if age < 7 else "A359", scheduled_aircraft="A359"),
                 flight(age, "B789", "INC", "TFU")]
        rows.extend(batch)
        (archive / (batch[0]["flight_date"] + ".json")).write_text(json.dumps(batch), encoding="utf8")
    db = insert(tmp_path, rows)
    output = tmp_path / "pages"
    build_pages(output, archive)
    bundle = json.loads((output / "data/bundle.json").read_text("utf8"))
    for a, b in (("HAK", "TSN"), ("INC", "TFU")):
        for days in (7, 14, 30):
            result = analyze_flight_pattern("3U6352", days, False, db, a, b)
            rating = bundle["ratings"][f"3U6352|{a}|{b}"][str(min(15, days))]
            assert rating[:2] == [result["stability_score"], result["stability_grade"]]
            ranking = compare_route(a, b, days=days, db_path=db)["flights"][0]
            assert rating[2] == ranking["recommend_score"]
            assert isinstance(rating[0], int)
            assert result["change_point"]["detected"] == (days >= 14 and a == "HAK")
    assert bundle["ratings"]["3U6352|HAK|TSN"]["7"][0] < bundle["ratings"]["3U6352|INC|TFU"]["7"][0]
