"""기본 토공표의 병합선, 공종과 표시 자릿수를 저장 후 재검사한다."""
from dataclasses import replace

import ezdxf
import pytest

from kpg.road_check import check
from kpg.road_plot import defaults, FORMS
from kpg.road_plot_dialog import Basic
from test_design_132 import app
from test_design_139 import saved, src
from test_design_134 import road
from test_design_158 import KIND

pytestmark = pytest.mark.unit


def test_table_controls(app, road, src, tmp_path):
    simple = saved(road.save(road.initial, tmp_path)[0]/"history.json")
    for s, expected in ((simple, True), (src, False)):
        d = Basic(None, s, KIND, 0, defaults(KIND))
        assert d.rp_table.isChecked() is expected
        d.rp_table.click()
        d.accept()
        assert d.cfg.rp_table is not expected
        d.deleteLater()


@pytest.mark.parametrize("form", FORMS)
def test_lines_and_quantities(src, tmp_path, form):
    cfg = replace(defaults(KIND), rp_table=True, form=form)
    folder, data = src.publish(tmp_path, {KIND: cfg}, include_table=True)
    assert check(folder, src).report["table"] == data["table"]
    d = ezdxf.readfile(folder/(KIND+".dxf"))
    assert [e.value for e in d.linetypes.get("CENTER").pattern_tags.tags if e.code == 49] == [
        1.25, -.25, .25, -.25]
    assert d.layers.get("표주요선").dxf.linetype == "CONTIN"
    m = d.modelspace()
    assert bool(m.query('*[layer=="지반선"]')) == (form != "토적표만")
    lines = m.query('LINE[layer=="표주요선"]')
    if form == "토적표없이":
        assert not lines
        return
    assert len(lines) == 144
    p = data["drawings"][KIND]["positions"][1]
    def rel(point):
        return (round(point.x-p["center_x"], 4), round(p["foot"]+66-point.y, 4))
    edges = {(rel(e.dxf.start), rel(e.dxf.end)) for e in lines}
    assert ((-44.4, 42), (-18, 42)) in edges and ((-54, 42), (-18, 42)) not in edges
    assert ((27.6, 36), (27.6, 66)) in edges and ((-8.4, 24), (18, 24)) in edges
    text = {rel(e.get_placement()[1]): e.dxf.text for e in m.query('TEXT[layer=="표내용문자"]')}
    assert text[18.2, 4.5] == "0+10.0000" and text[-18.2, 40.5] == "4.3"
    assert text[17.8, 40.5] == "미산정" and "4.25" not in text.values()
    assert "4.25" in {e.dxf.text for e in src.draw(KIND, cfg, layout=8).space.query("TEXT")}


def test_manual_zero_is_visible(src):
    cfg = replace(defaults(KIND), first=1, last=1, rp_table=True)
    row = src.rows[1]
    row["manual_m2"]["soil"] = row["area_m2"]["soil"] = 0
    assert "0.0" in {e.dxf.text for e in src.draw(KIND, cfg).space.query("TEXT")}
    row["manual_m2"].clear()
    row["hold_soil"] = False
    assert "0.0" not in {e.dxf.text for e in src.draw(KIND, cfg).space.query("TEXT")}
