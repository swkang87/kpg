"""설계 측점을 보존하는 도면 세로줄 이동."""
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from kpg.road_check import check, changes
from kpg.road_plot import Options
from kpg.road_plot_dialog import Drawing
from test_design_132 import app
from test_design_139 import src

pytestmark = pytest.mark.unit
KIND = "횡단면도"
PAIR = Options(columns=2, per_column=2, number_mode="수동출력", manual_numbers="18")


def test_mouse_transfer_and_restore(app, src, tmp_path):
    w = Drawing(None, src, tmp_path, KIND, 0, PAIR)
    w.show()
    app.processEvents()
    c = w.canvas
    def click(i):
        point = c.mapFromScene(c.boxes[i].center())
        QTest.mouseClick(c.viewport(), Qt.LeftButton, pos=point)
        assert c.selected == i
    click(0)
    assert w.plot.sizes == [2,1]
    w.add_section.trigger()
    assert w.cfg == PAIR
    QTest.keyClick(w, Qt.Key_F6)
    assert w.plot.sizes == [1,2] and w.plot.numbers == [18]
    assert [(p["column"],p["level"]) for p in w.plot.positions] == [(1,1),(2,1),(2,2)]
    w.arrangements.save(1, w.cfg, w.index)
    assert w.arrangements.read(1) == (w.cfg,0)
    with pytest.raises(ValueError, match="이미"):
        w.arrangements.save(1, PAIR, 0)
    def emit(cfg):
        return check(src.publish(tmp_path, {KIND: cfg})[0], src)
    a,b = emit(PAIR),emit(w.cfg)
    assert a.report["table"]["totals"] == b.report["table"]["totals"]
    fields = [r[2] for r in changes(a,b)]
    assert fields.count("세로줄·단") == 2 and fields.count("하단 중심(mm)") == 3
    w.remove_section.trigger()
    assert w.plot.sizes == [1,2]
    w.add_section.trigger()
    assert w.plot.sizes == [2,1]
    w.undo_layout.trigger()
    assert w.plot.sizes == [1,2]
    w.redo_layout.trigger()
    click(2)
    w.remove_section.trigger()
    assert "마지막" in w.info.text()
    QTest.keyClick(w, Qt.Key_Escape)
    assert c.selected is None and w.isVisible()
    w.deleteLater()


@pytest.mark.parametrize("sizes", [[],[0,3],[1,1],[1,True,1],[-1,4],[1.0,2],"3"])
def test_invalid_columns(src, sizes):
    with pytest.raises(ValueError, match="세로줄"):
        src.draw(KIND, replace(PAIR, column_counts=sizes))


def test_older_layout(src):
    p = src.draw(KIND, PAIR, layout=4)
    assert "column" not in p.positions[-1]
    assert p.positions[0]["ground_y"] == p.positions[-1]["ground_y"]
    assert src.draw(KIND, PAIR).positions[-1]["ground_y"] == 322
