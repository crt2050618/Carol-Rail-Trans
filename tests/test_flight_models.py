import asyncio

import pytest

from backend.aviation_ref import get_aircraft_info, normalize_aircraft_code
from backend.routers.aircraft import aircraft_photo


@pytest.mark.parametrize("raw,code,model", [
    ("B737", "B737", "737-700"),
    ("Boeing 737-800", "B738", "737-800"),
    ("737-81B", "B738", "737-800"),
    ("737 MAX 8", "B38M", "737-8"),
    ("B737-8", "B38M", "737-8"),
    ("A320-CEO", "A320", "A320ceo"),
    ("Airbus A320-214", "A320", "A320ceo"),
    ("A320-NEO", "A20N", "A320neo"),
    ("A320-271N", "A20N", "A320neo"),
    ("A321-253NX", "A21N", "A321neo"),
    ("A19N", "A19N", "A319neo"),
    ("B773", "B773", "777-300"),
    ("B77W", "B77W", "777-300ER"),
    ("A339", "A339", "A330-900"),
])
def test_manufacturer_names(raw, code, model):
    info = get_aircraft_info(raw)
    assert (info["code"], info["short"]) == (code, model)


def test_unspecified_families_and_invalid_photo_queries():
    for raw in ("737", "787", "A350", "A330", "A330neo"):
        assert normalize_aircraft_code(raw) == raw.upper()
    assert asyncio.run(aircraft_photo("../invalid")) == {"photos": []}
