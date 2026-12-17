"""쪽과 도면번호를 혼동하지 않고 한 장으로 돌아간다."""
import pytest
from PySide6.QtCore import Qt
from kpg.road_plot import Options
from kpg.road_plot_dialog import Drawing
from test_design_132 import app
from test_design_139 import src

pytestmark = pytest.mark.unit


def test_jump_by_page(app, src, tmp_path):
    cfg = Options(columns=1,per_column=2,selection=[2,0,1],number_mode="수동출력",manual_numbers="27,8")
    w = Drawing(None,src,tmp_path,"횡단면도",0,cfg)
    assert w.pages.count() == 2 and "27번" in w.pages.currentText()
    assert "0+20" in w.pages.itemData(0,Qt.ToolTipRole)
    w.go_page(0)
    assert w.stations.currentData() == 0
    w.go_page(1)
    assert w.index == 1 and w.canvas.paper.x() == 840 and "8번" in w.pages.currentText()
    w.canvas.fit()
    assert w.canvas.paper is None
    w.go_page(0)
    assert w.index == 2 and w.canvas.paper.x() == 0
    w.deleteLater()
