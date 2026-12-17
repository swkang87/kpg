"""RP 측점 이동, 새 자동번호 기준과 과거 배치 보존."""
from dataclasses import replace
import pytest
from kpg.road_plot import defaults, Options
from kpg.road_plot_dialog import Drawing, StartStation
from test_design_132 import app
from test_design_139 import src

pytestmark = pytest.mark.unit


def test_start_and_title(src, tmp_path, app, monkeypatch):
    cfg = replace(defaults("횡단면도"), horizontal=200, rp_gap=True, number_mode="자동출력", number_offset=30)
    w = Drawing(None, src, tmp_path, "횡단면도", 0, cfg)
    assert w.move_station.shortcut().toString() == "F4"
    def move(d):
        d.station.setEditText("0+10.0000")
        d.accept()
        return d.result()
    monkeypatch.setattr(StartStation, "exec", move)
    w.move_station.trigger()
    assert [p["station"] for p in w.plot.positions] == [10,20]
    assert [p["center_x"] for p in w.plot.positions] == [208,593]
    assert w.stations.currentData() == 1 and w.plot.numbers == [30]
    assert "(30)" in [e.dxf.text for e in w.plot.space.query("TEXT")]
    d = StartStation(w)
    d.station.setEditText("0+15")
    d.accept()
    assert not d.result() and d.notice.text()
    monkeypatch.setattr(StartStation, "exec", lambda d: 0)
    w.move_station.trigger()
    assert w.cfg.first == 1
    w.deleteLater()


def test_previous_layout(src):
    cfg = Options(horizontal=200, first=1, columns=2, per_column=1, number_mode="자동출력", number_offset=30)
    old = src.draw("횡단면도", cfg, layout=2)
    assert [p["center_x"] for p in old.positions] == [201,600] and old.numbers == [31]
    assert replace(cfg,rp_start=True).sheet_numbers(3) == [30,31,32]
