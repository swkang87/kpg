"""인쇄 간격과 설계 좌표, 번호별 측점 찾기를 분리한다."""
from copy import deepcopy
from dataclasses import replace
import pytest

from kpg.road_plot import Options
from kpg.road_check import check, changes
from kpg.road_plot_dialog import Basic, Drawing
from kpg.road_publication_dialog import CheckTable
from test_design_132 import app
from test_design_139 import coords, src

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("scale", [100, 200])
def test_paper_gap_only(src, scale):
    original = deepcopy(src.rows)
    cfg = Options(horizontal=scale)
    a = src.draw("횡단면도", cfg)
    b = src.draw("횡단면도", replace(cfg, rp_gap=True))
    for x, y in zip(coords(a.doc, "횡단계획선"), coords(b.doc, "횡단계획선"), strict=True):
        assert y[0][0] - x[0][0] == pytest.approx(.5)
        assert [v[0] for v in y[1:]] == [v[0] for v in x[1:]]
        assert [v[1]-y[0][1] for v in y] == [v[1]-x[0][1] for v in x]
    assert src.rows == original
    src.rows[1]["design"] = [(-3., 98.9), (0., 99.), (3., 99.)]
    with pytest.raises(ValueError, match="평탄"):
        src.draw("횡단면도", replace(cfg, rp_gap=True))


def test_page_lookup_and_delta(src, tmp_path, app):
    cfg = Options(columns=1, per_column=1, number_mode="수동출력", manual_numbers="11,15,17")
    basic = Basic(None, src, "횡단면도", 0, cfg)
    basic.gap.setChecked(True)
    basic.accept()
    assert basic.cfg.rp_gap
    a = check(src.publish(tmp_path, {"횡단면도":cfg})[0], src)
    cfg = replace(cfg, number_offset=100)
    b = check(src.publish(tmp_path, {"횡단면도":cfg})[0], src)
    assert [(r["쪽"],r["도면번호"]) for r in b.rows] == [("1","111"),("2","115"),("3","117")]
    assert [r[1] for r in changes(a,b)] == ["도면 배치"]*3
    w = Drawing(None, src, tmp_path, "횡단면도", 0, cfg)
    d = CheckTable(w)
    d.query.setText("11")
    d.accept()
    assert not d.result()
    d.query.setText("115")
    assert d.grid.currentRow() == 1 and d.grid.isRowHidden(0)
    d.accept()
    assert w.stations.currentData() == 1
    w.deleteLater()
    basic.deleteLater()
