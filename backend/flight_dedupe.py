"""Shared comparison for daily snapshots, Pages and local cleanup."""
from backend.aviation_ref import (REASSIGNED_IATA, REGIONAL_TYPES, airframe_correction, dated_airframe,
                                  flight_identity, get_airline_info,
                                  legacy_operator_label, legacy_radar_number, normalize_flight_no)
from backend.database import SOURCE_PRIORITY
from backend.flight_legs import (PENDING, RADAR, WESTERN_AIRLINES, merge_radar_times,
                                  remember, separate_radar_evidence)


def _legacy(row):
    return legacy_radar_number(row.get("flight_no"), row.get("callsign"), row.get("source"), row.get("registration"))


def leg_key(row, day=""):
    date = row.get("flight_date") or day
    number = flight_identity(_legacy(row) or row.get("flight_no"))
    origin = (row.get("origin") or "").strip().upper()
    dest = (row.get("destination") or "").strip().upper()
    if date and number and origin and dest:
        return date, number, origin, dest


def rank(row):
    return (SOURCE_PRIORITY.get(row.get("source"), 2),
            row.get("status") == PENDING,
            row.get("actual_aircraft") not in (None, "", "UNKNOWN"),
            bool(row.get("registration")),
            row.get("captured_at") or row.get("updated_at") or "",
            row["flight_no"])


def combine(group):
    ordered = sorted(group, key=rank, reverse=True)
    best = ordered[0].copy()
    # Keep an existing spelling so another leg's database key cannot collide.
    names = [r["flight_no"] for r in group]
    best["flight_no"] = min(names, key=lambda n: (n != normalize_flight_no(n), len(n), n))
    if len(set(names)) > 1 and any(n.startswith("CGZ") for n in names):
        # The winning GY row itself can still carry the obsolete operator.
        best.update(airline_iata="GY", airline_name="多彩贵州航空")
        for record in ordered:
            if record != best:
                best = remember(best, record)
    if any(_legacy(old) for item in ordered for old in item.get("prior_observations", [])):
        # A second label may have a different tail near midnight. Keep both
        # observations intact and never borrow its aircraft or timestamps.
        for item in ordered[1:]:
            if any(_legacy(raw)
                   and raw.get("callsign") == item.get("callsign")
                   and raw.get("captured_at") == item.get("captured_at")
                   for raw in item.get("prior_observations", [])):
                for original in item["prior_observations"]:
                    best = remember(best, original)
            else:
                best = remember(best, item)
        return best
    for other in ordered[1:]:
        if other.get("source") == "demo":
            continue
        # A newer hit can win a tie after a callsign or airframe correction.
        # Carry the original observations across that choice without nesting them.
        if other.get("prior_observations"):
            prior = list(best.get("prior_observations", []))
            for item in other["prior_observations"]:
                if item not in prior:
                    prior.append(item)
            best["prior_observations"] = prior
        if separate_radar_evidence(best, other):
            best = remember(best, other)
            continue
        if best.get("status") == PENDING or other.get("status") == PENDING:
            if best.get("source") in RADAR and other.get("source") in RADAR:
                best["status"] = PENDING
                best = remember(best, other)
            continue
        best = merge_radar_times(best, other)
        for field in ("dep_time_sched", "arr_time_sched", "scheduled_aircraft", "notes"):
            if not best.get(field) and other.get(field):
                best[field] = other[field]
        # Never attach another aircraft's transponder or registration.
        if best.get("actual_aircraft") == other.get("actual_aircraft"):
            for field, partner in (("registration", "icao_hex"), ("icao_hex", "registration")):
                if (not best.get(field) and other.get(field)
                        and (not best.get(partner) or best[partner] == other.get(partner))):
                    best[field] = other[field]
    return best


def client_records(rows, day):
    """Share the same resolved identities between the website and SQLite."""
    records = deduplicate(rows, day)
    for i, row in enumerate(records):
        records[i] = dated_airframe(row, day)
    return records


def deduplicate(rows, day=""):
    groups = {}
    for i, row in enumerate(rows):
        correct = _legacy(row)
        if correct:
            row = remember(dict(row, flight_no=correct, airline_iata=correct[:2],
                                airline_name=get_airline_info(correct[:2])["name_zh"]), row)
        elif (row.get("flight_no") or "")[:2] in REASSIGNED_IATA:
            label = legacy_operator_label(row.get("flight_no"), row.get("callsign"),
                                          row.get("source"), row.get("airline_name"))
            if label:
                row = remember(dict(row, callsign=label[0], airline_name=label[1]), row)
        source = row.get("source")
        if (source in RADAR or source in {"adsb_trace", "airport_ctu", "airport_hak", "airport_xmn", "airport_hgh", "radar_segment"}
                or (source in WESTERN_AIRLINES and row.get("model_source") == "tar1090")):
            correction = airframe_correction(row.get("registration"), row.get("icao_hex"),
                                             row.get("actual_aircraft"), row.get("flight_date") or day)
            if correction:
                model, url = correction
                row = remember(dict(row, actual_aircraft=model, model_source="airframe_reference",
                                    model_url=url), row)
                if row.get("capture_method") == "archive_regional" and model not in REGIONAL_TYPES:
                    row["capture_method"] = "archive_global"
        key = leg_key(row, day)
        # A fresh archive can use the IATA spelling while an older radar hit
        # still has the ICAO one. Both address the same SQLite row even when
        # the segment is unresolved. Never collapse unrelated unknown routes.
        if (not key and row.get("status") == PENDING and row.get("source") in RADAR
                and not row.get("origin") and not row.get("destination")
                and row.get("callsign") and row.get("registration") and row.get("icao_hex")
                and (row.get("flight_date") or day)):
            key = ("pending", row.get("flight_date") or day, normalize_flight_no(row["flight_no"]),
                   row["callsign"], row["registration"], row["icao_hex"], row.get("actual_aircraft"))
        groups.setdefault(key or i, []).append(row)
    return [combine(group) if len(group) > 1 else group[0] for group in groups.values()]
