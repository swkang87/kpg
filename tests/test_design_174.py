"""평면 도각과 길어깨 분할, 단일도로 초기화가 설계에 미치는 영향을 확인한다."""
from dataclasses import replace
import pytest

from kpg.road_plot import defaults
from kpg.road_plot_dialog import Basic, Drawing
from kpg.road_check import check
from test_design_132 import app
from test_design_139 import src, coords

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("kind", ["선형도", "계획평면도"])
def test_grid_and_labels(src, tmp_path, kind):
    cfg = defaults(kind)
    p = src.draw(kind, cfg)
    assert len(p.space.query('LINE[layer=="도각선"]')) == 24
    assert len(p.space.query('TEXT[layer=="도각좌표문자"]')) == 32
    labels = p.space.query('TEXT[layer=="측점문자"]')
    assert [(e.dxf.text, tuple(e.get_placement()[1])) for e in labels] == [
        (f"0+{x}.0000", (x, .5, 0)) for x in (0, 10, 20)]
    assert all(e.dxf.height == 2 and e.dxf.halign == 1 for e in labels)
    assert [e.get_placement()[1].x for e in p.space.query('TEXT[layer=="IP문자"]')] == [-6, 26]
    assert [len(edge) for edge in coords(p.doc, "길어깨선")] == [11]*4
    original = src.draw(kind, cfg, layout=10)
    assert len(original.space.query('LINE[layer=="도각선"]')) == 10
    assert coords(original.doc, "선형중심선") == coords(p.doc, "선형중심선")
    cfg = replace(cfg, grid_labels=2, shoulders=False, interval=20)
    d = src.draw(kind, cfg)
    assert not coords(d.doc, "길어깨선")
    assert len(d.space.query('TEXT[layer=="도각좌표문자"]')) == 8
    assert len(d.space.query('TEXT[layer=="측점문자"]')) == 2 and len(d.positions) == 3
    assert coords(p.doc, "절성토경계") == coords(d.doc, "절성토경계")
    check(src.publish(tmp_path, {kind:cfg})[0], src)


def test_plan_start(app, src, tmp_path):
    kind = "계획평면도"
    w = Drawing(None, src, tmp_path, kind, 1, defaults(kind), start_plan=True)
    assert w.init_plan.isVisible() and not w.canvas.scene().items()
    w.init_plan.trigger()
    assert w.stations.currentData() == 1 and w.canvas.scene().items()
    d = Basic(w, src, kind, 1, w.cfg)
    assert d.shoulders.isChecked() and d.inputs["plan_step"].value() == 1
    d.shoulders.click()
    d.inputs["grid_step"].setValue(0)
    d.accept()
    w.refresh(d.cfg)
    assert not w.plot.space.query('LINE[layer=="도각선"]')
    w.init_plan.trigger()
    assert w.cfg == replace(defaults(kind), plan_marks=True) and w.stations.currentData() == 1
    assert not w.folder
    w.deleteLater()


@pytest.mark.parametrize("changes", [dict(plan_step=0), dict(shoulders=1), dict(grid_labels=0)])
def test_plan_options(src, changes):
    with pytest.raises(ValueError):
        src.draw("선형도", replace(defaults("선형도"), **changes))
