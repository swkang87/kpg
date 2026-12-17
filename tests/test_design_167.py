"""같은 단에 남아도 이동한 표는 구간 수량과 분리해 확인한다."""
from dataclasses import replace
import pytest

from kpg.road_check_dialog import Difference, Review
from kpg.road_plot_dialog import Drawing
from test_design_132 import app
from test_design_139 import src
from test_design_158 import KIND, PAIR

pytestmark = pytest.mark.unit


def test_only_placement(app, src, tmp_path):
    w = Drawing(None, src, tmp_path, KIND, 0, PAIR)
    before = src.publish(tmp_path,{KIND:PAIR})[0]
    w.folder = src.publish(tmp_path,{KIND:replace(PAIR,column_counts=[1,2])})[0]
    d = Difference(Review(w))
    d.path.setText(str(before))
    d.load()
    d.filter.setCurrentIndex(2)
    assert not d.go.isEnabled() and d.table.currentRow() == -1
    d.filter.setCurrentIndex(1)
    assert d.table.rowCount() == 5 and d.go.isEnabled()
    assert d.label == "0+0.0000"
    assert d.table.item(0,2).text() == "하단 중심(mm)"
    w.deleteLater()
