"""RP 관찰 열과 실제 물량 번호, 전환점, 재개판과 출력의 대조."""
import csv
import json
from copy import deepcopy

import pytest

from kpg import road_mass
from kpg.report import sha256
from kpg.road_plot import Options
from kpg.road_quantity_csv import FIELDS, publish, quantity_rows
from test_design_132 import app
from test_design_134 import road
from test_design_139 import src, saved

pytestmark = pytest.mark.unit


def test_item_numbers_and_faces(src):
    rows = deepcopy(src.rows)
    rows[1]["face"] = "before"
    rows.insert(2, dict(rows[1], face="after"))
    data = quantity_rows(rows)
    assert data[0][1:4] == ["1", "2", "201"]
    assert data[0][10:12] == ["6", "7"]
    assert FIELDS[21] == "21.노반준비공 절토" and data[0][21] == "18"
    assert data[2][0].endswith("직전") and data[3][0].endswith("직후")
    assert data[2][1:4] == ["4.300000", "0.000000", ""]
    assert data[2][21] == ""
    with pytest.raises(ValueError, match="중복"):
        quantity_rows([*rows, rows[-1]])
    rows[0]["area_m2"]["soil"] = None
    with pytest.raises(ValueError, match="면적"):
        quantity_rows(rows)


def test_menus_and_archive(app, road, tmp_path):
    from kpg.road_mass_review import MassReview
    folder, _ = road.save(road.initial, tmp_path)
    f = road_mass.from_history(folder, sha256(folder/"history.json"))
    v = MassReview(None, f, road_mass.reopen(f))
    assert not v.apply_action.isEnabled()
    v.execute("sheet")
    assert v.apply_action.isEnabled() and v.apply_action.shortcut().toString() == "F2"
    v.panel.mark("soil")
    assert not v.ready()
    with pytest.raises(ValueError, match="조정"):
        publish(v, tmp_path, "미확정")
    v.panel.begin(True)
    assert v.ready()
    with pytest.raises(ValueError):
        publish(v, f, "test.csv")
    dest, name = publish(v, tmp_path, "검토.CSV")
    assert name == "검토.csv"
    assert sha256(dest/name) == json.loads((dest/"quantity.json").read_bytes())["sha256"]
    with (dest/name).open(encoding="utf-8-sig", newline="") as handle:
        assert list(csv.reader(handle)) == [list(FIELDS), *quantity_rows(v.record["sections"])]
    v.record["sections"][1]["area_m2"]["soil"] = 0.
    with pytest.raises(ValueError, match="채택"):
        publish(v, tmp_path, "다음")
    v.accept()
    assert v.result() == 1 and not v.adjusting()
    v.deleteLater()


def test_legacy_plot_and_layers(road, tmp_path):
    folder, _ = road.save(road.initial, tmp_path)
    src = saved(folder/"history.json")
    current = src.draw("횡단면도", Options())
    assert current.doc.layers.get("중심선").dxf.linetype == "CENTER"
    labels = {e.dxf.text for e in current.space.query("TEXT")}
    assert {"형상 절토 ㎡", "노반준비공 절토", "미산정"} <= labels
    old = src.draw("횡단면도", Options(), layout=1)
    assert old.doc.layers.get("중심선").dxf.linetype != "CENTER"
    assert "절토 합계 ㎡" in {e.dxf.text for e in old.space.query("TEXT")}
