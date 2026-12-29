"""Actual domestic takeoffs and landings published by Sanya Phoenix Airport."""
from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import re

import httpx

from backend.aviation_ref import (AIRCRAFT_TYPES, airframe_correction,
                                  normalize_aircraft_code, normalize_registration)
from backend.flight_legs import observed

BJT = timezone(timedelta(hours=8))
SITE = "https://www.sanyaairport.com"
SOURCE = "airport_syx"
# Airport status codes are directional. COM is airborne at the origin,
# not a landing at SYX. The relatedFlt list includes the marketing number
# on every codeshare row but excludes the operating number on its own row.
BOARDS = {"21": ("A", "ARR0"), "22": ("D", "DEP")}
FAMILIES = {
    "A319": {"A319", "A19N"}, "A320": {"A320", "A20N"}, "A321": {"A321", "A21N"},
    "A330": {"A332", "A333", "A339"}, "A350": {"A359", "A35K"},
    "B787": {"B788", "B789", "B78X"},
}


def _time(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", value):
        raise ValueError("Missing airport timestamp")
    return datetime.fromisoformat(value).replace(tzinfo=BJT)


def _matches(label, model):
    label = label.upper().strip().replace(" ", "")
    if label in FAMILIES:
        return model in FAMILIES[label]
    if re.fullmatch(r"A330-[23]\d\d", label):
        return model == "A33" + label[5]
    return normalize_aircraft_code(label) == model


def _board_day(item, board, day):
    # The arrival board is indexed by scheduled arrival. Its planDate may
    # be the previous departure date, even on a mixed page of codeshares.
    if not _belongs(item, board, day):
        return False
    if item["planDate"] == day + " 00:00:00":
        return True
    previous = str(datetime.fromisoformat(day).date() - timedelta(days=1))
    return (board == "21" and item["planDate"] == previous + " 00:00:00"
            and str(item.get("arrsdtDate") or "").startswith(previous + " "))


def _belongs(item, board, day):
    return (item["flightAttr"] == board and item["type"] == BOARDS[board][0]
            and str(_time(item["sdtDate"]).date()) == day)


def movement(item, board, day, airports, tails, now):
    """Report only the adjacent leg and the one actual timestamp this airport witnessed."""
    direction, status = BOARDS[board]
    fn = item["flightNumber"]
    if (item["flightType"] != "0"
            or item["flightStatus"] != status or item["primaryFlt"] != ""
            or not isinstance(item["relatedFlt"], str) or fn in item["relatedFlt"]
            or not re.fullmatch(r"[A-Z0-9]{2}\d{3,4}", fn) or fn[:2].isdigit()
            or not _board_day(item, board, day)):
        return
    a, b, via = item["originCode"], item["destinationCode"], item["viaCode"]
    if (not re.fullmatch(r"[A-Z]{6}", a+b) or a not in airports or b not in airports
            or a == b or (a if direction == "D" else b) != "SYX"
            or bool(via) != bool(item["via"]) or via is None):
        return
    if via:
        if not re.fullmatch("[A-Z]{3}", via) or via not in airports or via in (a, b):
            return
        if direction == "D":
            b = via
        else:
            a = via

    actual, scheduled = _time(item["adtDate"]), _time(item["sdtDate"])
    if (actual > now + timedelta(minutes=2)
            or not -timedelta(hours=2) <= actual - scheduled < timedelta(hours=12)):
        return
    if direction == "D":
        service = scheduled
        extra = dict(status="departed", dep_date_actual=str(actual.date()),
                     dep_time_sched=scheduled.strftime("%H:%M"), dep_time_actual=actual.strftime("%H:%M"))
    else:
        # Arrival pages are indexed by arrival day. Use scheduled departure
        # for the service date, including flights that crossed midnight.
        service = _time(item["arrsdtDate"])
        if (not timedelta(minutes=10) <= scheduled - service <= timedelta(hours=10)
                or not timedelta(minutes=5) <= actual - service <= timedelta(hours=18)):
            return
        extra = dict(status="landed", arr_date_actual=str(actual.date()),
                     dep_time_sched=service.strftime("%H:%M"), arr_time_sched=scheduled.strftime("%H:%M"),
                     arr_time_actual=actual.strftime("%H:%M"))
    raw = item["registration"].strip().upper()
    if not re.fullmatch(r"(?:B-?)?\d[A-Z0-9]{3}", raw):
        return
    tail = normalize_registration("B-" + raw[-4:])
    if not tails.get(tail):
        return
    model, hx = tails[tail]
    correction = airframe_correction(tail, hx, model)
    if correction:
        model, extra["model_url"] = correction
    if model not in AIRCRAFT_TYPES or not _matches(item["aircraftType"], model):
        return
    return observed(fn, str(service.date()), a, b, model, SOURCE, now, tail, hx,
                    model_source="airframe_reference" if correction else "tar1090", **extra)


def rows(items, board, day, airports, tails, now):
    groups = defaultdict(list)
    for item in items:
        try:
            row = movement(item, board, day, airports, tails, now)
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            continue
        if row:
            groups[row["flight_date"], row["flight_no"], row["origin"]].append(row)
    return [group[0] for group in groups.values() if all(r == group[0] for r in group)]


def page_data(payload, board, day, page):
    data = payload["data"]
    items, total = data["content"], data["totalPages"]
    count = data["totalElements"]
    if (str(payload["code"]) != "200" or not isinstance(items, list) or not 0 < len(items) <= 20
            or data["size"] != 20 or type(total) is not int or not 1 <= page <= total <= 120
            or type(count) is not int or (count + 19) // 20 != total
            or len(items) != min(20, count - 20 * (page - 1))
            or data["first"] is not (page == 1) or data["last"] is not (page == total)
            or not all(_belongs(r, board, day) for r in items)
            or not any(_board_day(r, board, day) for r in items)):
        raise ValueError("Unexpected Sanya board")
    return items, total


async def collect(client, state, now, airports, tails, events):
    """One page per direction per sweep, then stop. Retry late flights once."""
    if now.hour < 2 or not tails:
        return
    day = str(now.date() - timedelta(days=1))
    if state.get("day") != day:
        state.update(day=day, pages={"21": 1, "22": 1}, late=[], previous={}, deferred={}, totals={})
    attempted = 0
    deferred = state.setdefault("deferred", {})
    for board in BOARDS:
        retry = next((k for k, due in deferred.items() if k.startswith(board + "-") and due <= now.isoformat()), None)
        page = int(retry.split("-")[1]) if retry else state["pages"][board]
        late = (not page and now.hour >= 10 and board not in state["late"]
                and not any(k.startswith(board + "-") for k in deferred))
        if late:
            page = 1
        if not page:
            continue
        if attempted:
            await asyncio.sleep(3)
        attempted += 1
        try:
            response = await client.get(SITE + "/appsvr/pageHbdt",
                                        params=dict(flightNumber="", planDate=day, flightAttr=board, size=20, page=page),
                                        headers={"Referer": SITE + "/ddhb"}, follow_redirects=False)
            response.raise_for_status()
            if len(response.content) > 250_000:
                raise ValueError("Oversized Sanya page")
            items, total = page_data(response.json(), board, day, page)
            marker = [items[0]["flightNumber"], items[0]["sdtDate"], items[-1]["flightNumber"]]
            if not late and state["previous"].get(board) == marker:
                raise ValueError("Repeated Sanya page")
        except (httpx.HTTPStatusError, httpx.TimeoutException, ValueError, KeyError, TypeError) as exc:
            # Respect server refusals. A broken page in one direction must
            # not indefinitely block either the other direction or later pages.
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code not in (502, 503, 504):
                raise
            if len(deferred) >= 6 and not retry:
                raise
            if not late:
                deferred[board + "-" + str(page)] = (now + timedelta(hours=1)).isoformat(timespec="seconds")
                if not retry:
                    state["pages"][board] = page + 1 if page < state.get("totals", {}).get(board, 1) else 0
            continue
        fresh = rows(items, board, day, airports, tails, now)
        events.extend(fresh)
        state["checked"] += 1
        state["received"] += len(fresh)
        state.setdefault("totals", {})[board] = total
        if retry:
            deferred.pop(retry)
            if not state["pages"][board] and page == 1 and total > 1:
                state["pages"][board] = 2
        elif late:
            state["late"].append(board)
        else:
            state["previous"][board] = marker
            state["pages"][board] = page + 1 if page < total else 0
    if attempted and not state["checked"]:
        raise ValueError("Sanya airport temporarily unavailable")
