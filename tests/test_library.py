import json
import re
from datetime import date
from pathlib import Path

from backend.seed_data import FLEET_REFERENCE
import update_liveries as lib
import pytest


@pytest.mark.parametrize("display", ["1-January 2027", "01-January-2027", "1 January&nbsp;2027"])
def test_world_update_date_accepts_published_separators(display):
    assert lib.parse_world(f"<b>Last Updated:</b> {display}.")[0] == date(2027, 1, 1)


@pytest.mark.parametrize("header", [
    "1-January 2027", "Last Updated: 31-February 2027", "Last Updated: 1-January 20271",
    "Last Updated: January 2027", "Last Updated: 1-12-2026",
])
def test_unverified_catalog_date_still_rejected(header):
    with pytest.raises(ValueError):
        lib.parse_world(header)


def test_catalog_registration_identity():
    catalog = json.loads(Path("cloud_data/liveries.json").read_bytes())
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
    assert {reg.replace("-", "") for reg in catalog["status"]} == set(aircraft)
    assert set(catalog["commons"]) <= set(catalog["status"])
    for reg, filename in catalog["commons"].items():
        assert re.search(r"(?<![A-Z0-9])" + re.escape(reg) + r"(?![A-Z0-9])", filename)


def test_paint_evidence_and_registration_boundaries():
    assert not lib.agree("Beautiful Sichuan", "Beautiful Sichuan II")
    assert lib.agree("Happy Chongqing", "Happy Chongqing (幸福重庆) Livery")
    page = """<table><tr><th>分类</th><th>彩绘内容</th><th>机型</th><th>编号</th><th>状态</th></tr>
      <tr><td rowspan="2">联盟</td><td rowspan="2">天合联盟</td>
      <td rowspan="2">空中客车A320</td><td>B-1001、B-1002</td><td>现役</td></tr>
      <tr><td>B-1003</td><td>恢复标准涂装</td></tr></table>"""
    assert [(r, state) for r, _, _, state in lib.wiki_rows(page)] == [
        ("B-1001", "active"), ("B-1002", "active"), ("B-1003", "changed")]
    sample = '<figure><a href="/wiki/File:B-12345_at_PEK.jpg">SkyTeam</a></figure>'
    assert list(lib.gallery(sample))[0][0] == "B-12345"
    assert not list(lib.gallery(sample.replace("at_PEK", "and_B-5555")))


def test_no_destructive_reclassification(monkeypatch):
    catalog = json.loads(lib.CATALOG.read_bytes())
    day = date.fromisoformat(catalog["checked"])
    original = catalog["photos"].copy()
    with pytest.raises(ValueError):
        lib.update(catalog, {"world": "Last Updated: 18-December-2026"}, day, set())
    rows = {reg: (a["name"], model, theme) for a in catalog["airlines"]
            for model, reg, theme in a["planes"] if not reg.startswith("B-9ZZ")}
    rows.pop("B-5976")
    rows["B-2002"] = ("China Eastern Airlines", "Boeing 777-300ER", "different")
    rows["B-9ZZZ"] = ("Air China", "Airbus A320", "Test")
    monkeypatch.setattr(lib, "parse_world", lambda page: (day, rows))
    for _ in range(2):
        lib.update(catalog, {"world": ""}, day, {("B5976", "MU")})
        assert catalog["status"]["B-5976"] == "unknown"
        assert catalog["status"]["B-2002"] == "unknown"
        assert catalog["photos"] == original
        assert sum(r[1] == "B-9ZZZ" for a in catalog["airlines"] for r in a["planes"]) == 1


def test_desktop_catalog_uses_newer_sync_only(tmp_path, monkeypatch):
    from backend import main
    monkeypatch.setattr(main, "BASE_DIR", tmp_path)
    local = tmp_path / "cloud_data/liveries.json"
    remote = tmp_path / "data/auto_sync/repo/cloud_data/liveries.json"
    for path in (local, remote):
        path.parent.mkdir(parents=True)
    local.write_text('{"checked":"2026-12-23","airlines":[{}]}')
    assert main.livery_catalog().path == local
    remote.write_text('{"checked":"2026-12-24","airlines":[{}]}')
    assert main.livery_catalog().path == remote
    remote.write_text('{"checked":"2026-12-24","airlines":[]}')
    assert main.livery_catalog().path == local
    remote.write_text('{')
    assert main.livery_catalog().path == local
