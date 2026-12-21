"""Taoyuan International Airport public CSV. Completed mainland legs only."""
import asyncio
import csv
import io
import re

import httpx

from backend.aviation_ref import get_airline_info, flight_no_to_callsign

TPE = "https://odp.taoyuan-airport.com/dataset/2023081816?format=csv"
# Restrict conversion to explicit model variants in the feed.
MODELS = {
    "A320-200": "A320", "A320-NEO": "A20N", "A321-200": "A321",
    "A321-211": "A321", "A321-231": "A321", "A321-271N": "A21N", "A321-251NX": "A21N",
    "A330-200": "A332", "A330-243": "A332", "A330-300": "A333", "A350-900": "A359",
    "B737-800": "B738", "B777-300ER": "B77W", "B787-8": "B788", "B787-9": "B789",
    "B787-10": "B78X",
}


def completed(text, day, airports, now):
    reader = csv.reader(io.StringIO(text))
    header = next(reader, [])
    if len(header) != 20 or header[6] != "表訂日期" or header[14] != "機型":
        return []
    results = []
    for x in reader:
        if len(x) != 20 or x[6] != day or x[10] not in airports:
            continue
        if (x[1], x[19]) not in {("A", "To Gate"), ("D", "Flew")}:
            continue
        ac = MODELS.get(x[14].strip().upper())
        airline = x[2].strip()
        fn = airline + x[4].strip()
        if not ac or not re.fullmatch("[A-Z0-9]{2}[0-9]{1,4}[A-Z]?", fn):
            continue
        origin, dest = (x[10], "TPE") if x[1] == "A" else ("TPE", x[10])
        results.append(dict(flight_no=fn, callsign=flight_no_to_callsign(fn), flight_date=day,
                            airline_iata=airline, airline_name=get_airline_info(airline)["name_zh"],
                            origin=origin, destination=dest, actual_aircraft=ac, registration="",
                            icao_hex="", source="airport_tpe", captured_at=now.isoformat(timespec="seconds")))
    return results


async def fetch(now, airports):
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        for attempt in range(2):
            try:
                response = await client.get(TPE)
                response.raise_for_status()
                return completed(response.content.decode("utf-8-sig"), now.date().isoformat(), airports, now)
            except httpx.HTTPStatusError as exc:
                print("TPE HTTP", exc.response.status_code)
                if exc.response.status_code < 500:
                    break
            except (httpx.HTTPError, UnicodeError, csv.Error) as exc:
                print("TPE unavailable:", type(exc).__name__)
            if not attempt:
                await asyncio.sleep(2)
    return []


def fill(records, airport_rows):
    added = 0
    for row in airport_rows:
        key = f"{row['flight_no']}|{row['origin']}"
        if key not in records and f"{row['flight_no']}|" not in records:
            records[key] = row
            added += 1
    return added
