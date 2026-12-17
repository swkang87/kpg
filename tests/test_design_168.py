"""출력 범위와 배치 경고 조회를 분리한다."""
import pytest
from kpg.road_check_dialog import LayoutReview
from kpg.road_plot import Options
from test_design_132 import app
from test_design_139 import src

pytestmark = pytest.mark.unit


def test_warning_navigation(app,src):
    p = src.draw("횡단면도",Options(columns=1,per_column=2))
    for i,r in enumerate(p.layout_checks):
        r["notes"] = ["겹침"] if i == 1 else []
    d = LayoutReview(None,p,True)
    d.pages.setCurrentIndex(2)
    assert d.table.currentRow() == 2
    d.warnings.setChecked(True)
    assert not d.go.isEnabled() and d.table.currentRow() == -1
    d.pages.setCurrentIndex(1)
    assert d.go.isEnabled() and d.table.currentRow() == 1 and len(p.positions) == 3
    assert d.table.item(1,2).text() == "1줄 2단"
    d.go.click()
    assert d.result() == 2
    d.deleteLater()
