"""측점 정보 선택, 구배 표시와 다음장 도면 배치."""
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from designcore.road import build_profile
from kpg.road_plot import defaults
from kpg.road_plot_dialog import Drawing, CheckTable
from kpg.station_info import StationInfo, UNKNOWN
from test_design_132 import app
from test_design_134 import road
from test_design_139 import src

pytestmark = pytest.mark.unit


def test_grade_at_vertex():
    p = [dict(station_m=s, elevation_m=z) for s, z in [(0,99), (10,99.2), (20,99)]]
    grade = build_profile(p).grade_pct
    assert [grade(s) for s in (0, 10, 13, 20)] == [2, 2, -2, -2]
    with pytest.raises(ValueError):
        grade(21)
    p[1]["curve_length_m"] = 10
    grade = build_profile(p).grade_pct
    assert [grade(s) for s in (5, 7.5, 10, 12.5, 15)] == [2, 1, 0, -1, -2]


def test_preview_selection(road, app):
    state = road.initial
    state.project["additional_stations_m"] = [13]
    rows = road.preview(state)["sections"]
    w = StationInfo(None, state.project, rows, 1)
    w.show()
    app.processEvents()
    model = w.grid.model()
    assert w.preview.row is rows[1]
    assert model.values(1)[6:10] == (UNKNOWN,)*4
    assert model.values(1)[14:] == ("0.00000", "10.00000", "90-0-0.00")
    QTest.keyClick(w.grid, Qt.Key_Down)
    assert w.preview.row["station_m"] == 13 and model.values(2)[1] == "13.000000"
    QTest.keyClick(w.grid, Qt.Key_Escape)
    assert not w.result()
    w.deleteLater()


def test_next_tail(app, src, tmp_path):
    cfg = replace(defaults("횡단면도"), columns=1, per_column=1)
    w = Drawing(None, src, tmp_path, "횡단면도", 0, cfg)
    assert w.next_sheet.shortcut().toString() == "Ctrl+PgDown"
    w.next_sheet.trigger()
    assert [r["station"] for r in w.plot.positions] == [10,20]
    assert [r["center_x"] for r in w.plot.positions] == [208,593]
    assert w.stations.currentData() == 1 and w.cfg.selection == [1,2]
    w.next_sheet.trigger()
    assert "마지막" in w.info.text() and w.stations.currentData() == 1
    w.previous_sheet.trigger()
    assert w.cfg == cfg and w.stations.currentData() == 0
    w.deleteLater()


def test_numbered_pages(app, src, tmp_path):
    cfg = replace(defaults("횡단면도"), columns=1, per_column=1, selection=[2,0,1],
                  number_mode="수동출력", manual_numbers="42,8,17")
    w = Drawing(None, src, tmp_path, "횡단면도", 2, cfg)
    for i, number in [(0,8),(1,17)]:
        w.next_sheet.trigger()
        assert str(number) in w.info.text() and w.index == w.stations.currentData() == i
    assert w.cfg == cfg and w.plot.numbers == [42,8,17]
    d = CheckTable(w)
    assert d.rows[1]["도면번호"] == 17 and d.rows[1]["토사 채택(㎡)"] == 4.3
    w.previous_sheet.trigger()
    assert w.index == 0
    w.deleteLater()
