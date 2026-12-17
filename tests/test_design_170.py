"""직원이 선택한 줄에서 움직일 측점과 실제 출력 범위를 확인한다."""
import pytest
from kpg.road_plot import Options
from kpg.road_plot_dialog import Drawing, OutputName
from test_design_132 import app
from test_design_139 import src
from test_design_158 import KIND, PAIR

pytestmark = pytest.mark.unit


def test_visible_target(app,src,tmp_path):
    w = Drawing(None,src,tmp_path,KIND,0,PAIR)
    w.pick_cell(0)
    assert "F6  0+10.0000" in w.guide.text()
    w.transfer(-1)
    assert "F5  0+10.0000" in w.guide.text()
    w.refresh(Options(columns=1,per_column=2),index=2)
    d = OutputName(w,False)
    assert "2장 3단면" in d.scope.text()
    d.only.setChecked(True)
    assert "0+20.0000" in d.scope.text() and "0+10.0000" not in d.scope.text()
    d.reject()
    assert w.index == 2 and not w.folder
    w.deleteLater()


def test_vertical_extent(src):
    row = src.rows[1]
    row["surface"] = row["design"] = [(x,99.2) for x,z in row["design"]]
    cfg = Options(columns=3,per_column=1,rp_gap=True)
    def lines(layout):
        p = src.draw(KIND,cfg,layout=layout)
        return [(e.dxf.start.y,e.dxf.end.y) for e in p.space.query('LINE[layer=="횡단계획선"]')]
    assert lines(6)[2] == pytest.approx((340,292))
    for result, y in zip(lines(7), [322,322,320,320,322,322], strict=True):
        assert result == pytest.approx((y+20,y-30))
