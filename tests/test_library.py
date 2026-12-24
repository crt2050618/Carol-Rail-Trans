import json
import re
from pathlib import Path

from backend.seed_data import FLEET_REFERENCE


def test_catalog_registration_identity():
    catalog = json.loads(Path("frontend/liveries.json").read_bytes())
    aircraft = {}
    for airline in catalog["airlines"]:
        assert airline["name"] and airline["planes"]
        assert not airline["code"] or re.fullmatch("[A-Z0-9]{2}", airline["code"])
        for model, reg, theme in airline["planes"]:
            assert model and theme and re.fullmatch("[A-Z0-9-]+", reg)
            assert reg.replace("-", "") not in aircraft
            aircraft[reg.replace("-", "")] = airline["name"], model, theme
    assert len(aircraft) >= 1800
    assert aircraft["B2002"][0] == "China Eastern Airlines"
    assert "进博号" in aircraft["B2002"][2]
    assert aircraft["B5976"][1] == "Airbus A330-300"
    assert all(r.replace("-", "") in aircraft for r in catalog["photos"])
    assert len(set(catalog["photos"].values())) == len(catalog["photos"])
    assert [x["registration"] for x in FLEET_REFERENCE if "进博号" in x["livery_name"]] == ["B-2002"]
