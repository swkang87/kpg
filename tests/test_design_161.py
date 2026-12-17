"""선택 표시와 도구줄을 같은 명령에 연결한다."""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from kpg.road_plot_dialog import Drawing
from test_design_132 import app
from test_design_139 import src
from test_design_158 import PAIR, KIND

pytestmark = pytest.mark.unit


def test_toolbar(app, src, tmp_path):
    w = Drawing(None, src, tmp_path, KIND, 0, PAIR)
    w.show()
    app.processEvents()
    assert not w.remove_section.isEnabled()
    w.pick_cell(0)
    assert "0+10.0000" in w.remove_section.toolTip()
    w.tools[w.remove_section].click()
    assert w.plot.sizes == [1,2]
    c = w.canvas
    a = c.mapFromScene(c.boxes[2].center())
    b = a + c.rect().topRight()/30
    QTest.mousePress(c.viewport(), Qt.LeftButton, pos=a)
    QTest.mouseMove(c.viewport(), b)
    QTest.mouseRelease(c.viewport(), Qt.LeftButton, pos=b)
    assert c.selected == 0
    w.pick_cell(-1)
    assert not w.add_section.isEnabled() and w.undo_layout.isEnabled()
    w.deleteLater()
