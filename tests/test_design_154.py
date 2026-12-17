"""임의 배치의 도면 순서와 전 구간 토적표를 구분한다."""
from dataclasses import replace

import pytest

from kpg.road_plot import defaults
from kpg.road_check import check, changes
from kpg.road_plot_dialog import ArrangeSections, Drawing, Basic
from test_design_132 import app
from test_design_139 import src

pytestmark = pytest.mark.unit


def test_order(app, src, tmp_path, monkeypatch):
    cfg = replace(defaults("횡단면도"), columns=1, per_column=1, number_mode="자동출력", number_offset=30)
    w = Drawing(None, src, tmp_path, "횡단면도", 1, cfg)
    assert w.custom.shortcut().toString() == "Ctrl+F5"
    def choose(d):
        d.accept()
        assert not d.result()
        for i in (2, 1, 1, 0):
            d.available.setCurrentRow(i)
            d.add()
        assert d.order == [2,1,0]
        d.remove()
        d.accept()
        return d.result()
    monkeypatch.setattr(ArrangeSections, "exec", choose)
    w.custom.trigger()
    assert w.cfg.selection == [2,1] and w.stations.currentData() == 2
    w.stations.setCurrentIndex(1)
    w.locate()
    assert w.index == 1
    w.arrangements.save(1, w.cfg, 1)
    assert w.arrangements.read(1) == (w.cfg,1)
    result = check(src.publish(tmp_path, {"횡단면도":w.cfg})[0],src)
    assert [r["도면번호"] for r in result.rows] == ["","31","30"]
    assert result.rows[1]["토사 채택(㎡)"] == "4.3"
    # 시점과 종점이 6, 가운데 수동 채택 4.3인 두 10 m 구간 전체를 유지한다.
    assert result.report["table"]["totals"]["cut_m3"] == 2 * 10 * (6 + 4.3) / 2 == 103
    b = Basic(w,src,w.kind,1,w.cfg)
    b.accept()
    assert b.cfg.selection == [2,1]
    b.inputs["first"].setCurrentIndex(1)
    b.accept()
    assert b.cfg.selection is None
    monkeypatch.setattr(ArrangeSections,"exec",lambda d: 0)
    w.custom.trigger()
    assert w.stations.currentData() == 1 and w.cfg.selection == [2,1]
    monkeypatch.setattr(ArrangeSections,"exec",lambda d: d.reset() or d.result())
    w.custom.trigger()
    assert not w.cfg.selection and w.stations.count() == 3
    w.deleteLater()


@pytest.mark.parametrize("indices", [[], [True], [1,1], [-1], [3], "1"])
def test_bad_selection(src, indices):
    with pytest.raises(ValueError, match="임의"):
        src.draw("횡단면도", replace(defaults("횡단면도"),selection=indices))


def test_swap_same_page(src, tmp_path):
    def emit(indices):
        cfg = replace(defaults("횡단면도"),selection=indices)
        return check(src.publish(tmp_path, {"횡단면도":cfg})[0], src)
    delta = changes(emit([0,2]), emit([2,0]))
    assert [(r[1],r[2]) for r in delta] == [("도면 배치","배치 순서")]*2
