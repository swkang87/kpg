"""종단면도 시작측점과 텍스트 간격을 설계 측점과 분리한다."""
from copy import deepcopy
from dataclasses import replace

import pytest
from kpg.road_plot import defaults
from kpg.road_plot_dialog import Basic, Drawing, StartStation
from kpg.road_check import check
from test_design_132 import app
from test_design_139 import src, coords

pytestmark = pytest.mark.unit
KIND = "종단면도"


def test_interval_keeps_profile_and_station_grid(src, tmp_path):
    cfg = defaults(KIND)
    before = deepcopy(src.rows)
    full = src.draw(KIND, cfg)
    cfg = replace(cfg, interval=20)
    partial = src.draw(KIND, cfg)
    assert full.positions == partial.positions
    assert all(r["pole"] == 94 for r in partial.positions)
    for name in ("종단계획선", "종단지반선"):
        assert coords(full.doc, name) == coords(partial.doc, name)
    assert len(partial.space.query('LINE[layer=="수직그리드"]')) == 3
    assert len(partial.space.query('LINE[layer=="표주요선"]')) == 12
    def marks(p):
        return {e.dxf.text: e for e in p.space.query('TEXT[layer=="표내용문자"]')}
    assert "No   1" not in marks(partial) and "No   2" in marks(partial)
    e = marks(full)["No   1"]
    assert (e.dxf.height, e.dxf.rotation, e.dxf.halign) == (2.5, 90, 2)
    assert tuple(e.get_placement()[1]) == pytest.approx((86.3+10/1.2, 44, 0))
    assert "0+10.0000" in marks(src.draw(KIND, cfg, layout=9))
    assert src.rows == before
    folder, _ = src.publish(tmp_path, {KIND:cfg})
    check(folder, src)


def test_profile_dialog_and_start(app, src, tmp_path, monkeypatch):
    d = Basic(None, src, KIND, 0, defaults(KIND))
    assert d.inputs["horizontal"].value() == 1200 and d.inputs["vertical"].value() == 100
    assert d.auto.isChecked() and not d.inputs["pole"].isEnabled()
    next(b for b in d.auto.group().buttons() if b is not d.auto).click()
    assert d.inputs["pole"].isEnabled()
    d.inputs["pole"].setValue(92)
    d.inputs["interval"].setValue(10)
    d.accept()
    w = Drawing(None, src, tmp_path, KIND, 0, d.cfg)
    assert w.move_station.isVisible() and w.move_station.shortcut().toString() == "F4"
    assert w.plot.positions[0]["pole"] == 92
    def start(dialog):
        dialog.station.setEditText("10")
        dialog.accept()
        return dialog.result()
    monkeypatch.setattr(StartStation, "exec", start)
    w.move_station.trigger()
    assert w.index == w.stations.currentData() == 1
    assert w.cfg.interval == 10 and "0+10.0000 - 0+20.0000" in w.windowTitle()
    assert len(w.plot.positions) == 2
    prev = w.cfg
    move = StartStation(w)
    move.station.setEditText("20")
    move.accept()
    assert not move.result() and "끝측점" in move.notice.text()
    move.reject()
    assert w.cfg == prev
    w.deleteLater()
    d.deleteLater()


def test_grade_text_and_anchor(src):
    src.project["profile"].insert(1, dict(station_m=10, elevation_m=99.2))
    src.rows[1]["design_z_m"] = 99.2
    p = src.draw(KIND, defaults(KIND))
    slopes = [e for e in p.space.query("TEXT") if e.dxf.text.startswith("S=")]
    assert [e.dxf.text for e in slopes] == ["S=2.0000%", "S=-2.0000%"]
    assert tuple(slopes[0].get_placement()[1]) == pytest.approx((85.3+5/1.2, 130.85, 0))
    assert [e.dxf.text for e in p.space.query("TEXT")].count("H=0.20 L=10.00") == 2
