"""발행 점검과 실행 취소 뒤에도 원래 도면과 측점을 찾는다."""
from dataclasses import replace
import pytest
from kpg.road_plot_dialog import Drawing, LayoutReview
from kpg.road_plot import Options
from test_design_132 import app
from test_design_139 import src

pytestmark = pytest.mark.unit


def test_only_page_jump(app,src,tmp_path,monkeypatch):
    cfg = Options(columns=1, per_column=2, selection=[1,2,0])
    w = Drawing(None,src,tmp_path,"횡단면도",1,cfg)
    page = src.single_sheet(cfg,w.plot,2)
    monkeypatch.setattr(LayoutReview,"exec",lambda d: d.table.selectRow(0) or 2)
    src.rows[0]["entered_ground"] = [(-3,100),(-2.55,100),(0,100),(3,100)]
    assert not w.layout_review(cfg=page)
    assert w.cfg == cfg and w.index == 0 and w.pages.currentIndex() == 1
    assert w.canvas.paper.x() == 840 and not w.history
    w.deleteLater()


def test_tail_undo(app,src,tmp_path):
    cfg = Options(columns=1,per_column=1)
    w = Drawing(None,src,tmp_path,"횡단면도",0,cfg)
    w.turn_sheet(1)
    tail = w.cfg
    w.refresh(replace(w.cfg,grid=True))
    w.undo_layout.trigger()
    assert w.cfg == tail
    w.redo_layout.trigger()
    assert w.cfg.grid and w.prior_layout == (cfg,0)
    w.turn_sheet(-1)
    assert w.cfg == cfg and w.index == 0
    w.undo_layout.trigger()
    assert w.prior_layout == (cfg,0)
    w.deleteLater()
