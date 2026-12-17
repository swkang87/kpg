"""임의 배치의 순서와 복귀 측점을 구분한다."""
import pytest

from kpg.road_plot import Options
from kpg.road_plot_dialog import ArrangeSections, Drawing
from test_design_132 import app
from test_design_139 import src

pytestmark = pytest.mark.unit


def test_copy_and_reorder(app, src, tmp_path):
    cfg = Options(selection=[2,0,1], columns=1, per_column=2, column_counts=[2,1])
    w = Drawing(None, src, tmp_path, "횡단면도", 0, cfg)
    d = ArrangeSections(w)
    d.copy_order(True)
    assert d.order == [2,0]
    d.shift(-1)
    d.shift(-1)
    assert d.order == [0,2]
    d.reject()
    assert w.cfg == cfg and w.index == 0 and w.cfg.selection == [2,0,1]
    d = ArrangeSections(w)
    d.copy_order(False)
    d.shift(1)
    d.accept()
    assert d.cfg.selection == [2,1,0] and d.cfg.column_counts == [2,1]
    w.deleteLater()
