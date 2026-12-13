"""편집기의 원본·수정 횡단 중첩을 합성 자료로 검증한다."""
from copy import deepcopy
from pathlib import Path

import pytest

from kpg.design_overlay import Comparison, SiteComparison, comparison_summary

pytestmark = pytest.mark.unit
EXAMPLE = Path(__file__).resolve().parents[2] / "examples/design"


def _project():
    return dict(axis=dict(start=[0, 0], end=[100, 0], interval_m=10), vertical_datum="합성",
                horizontal_crs="국지", length_unit="m")


def _row(*, left=-2., right=2., level=9., **changes):
    return dict(block_id="A", station_m=10, face="single", e_m=10, n_m=0, right_e=0, right_n=-1,
                ground=[[left, 10], [right, 10]], design=[[left, level], [right, level]],
                cut_m2=(right-left)*max(10-level, 0), fill_m2=(right-left)*max(level-10, 0),
                issue="") | changes


def test_site_separates_shared_width_and_whole_section_without_changing_source():
    original = dict(rows=[_row(block_id="B", level=8), _row()])
    frozen = deepcopy(original)
    comparison = SiteComparison(original, _project())
    # 기선은 그대로 두고 측점 간격만 바꾼 경우 기존 위치의 단면은 비교할 수 있다.
    current = _project()
    current["axis"]["interval_m"] = 5
    info, old = comparison.at(_row(left=0, right=3, level=11), current)
    assert original == frozen and old == original["rows"][1]
    assert info["design_peak_dz_m"] == 2 and info["ground_peak_dz_m"] == 0
    assert (info["area_left_m"], info["area_right_m"], info["area_width_m"]) == (0, 2, 2)
    assert (info["delta_cut_m2"], info["delta_fill_m2"]) == (-2, 2)
    assert (info["full_delta_cut_m2"], info["full_delta_fill_m2"]) == (-4, 3)
    title, peaks, areas = comparison_summary(info, site=True)
    assert "현재 - 편집 전" in title and "공통폭" in title and "계획 +2.000 m" in peaks
    assert "(-2.000) ㎡" in areas and "(+2.000) ㎡" in areas
    (title+peaks+areas).encode("cp949")


@pytest.mark.parametrize("changes,reason", [
    (dict(block_id="C"), "블록"),
    (dict(station_m=10.000001), "측점"),
    (dict(face="after"), "직전·직후"),
    (dict(n_m=1), "측선 위치"),
    (dict(right_e=1), "방향"),
    (dict(ground=[]), "결측"),
    (dict(issue="사면 미교차"), "현재 사면"),
    (dict(cut_m2=None), "미산정"),
    (dict(design=[[1, 10]]), "폭이 0"),
    (dict(left=2., right=4.), "공통폭"),
])
def test_site_refuses_cross_block_other_face_and_unavailable_values(changes, reason):
    baseline = dict(rows=[_row(), _row(block_id="B", station_m=10.000001)])
    info, old = SiteComparison(baseline, _project()).at(_row(**changes), _project())
    assert old is None and "delta_cut_m2" not in info and reason in info["status"]
    info["status"].encode("cp949")


def test_missing_baseline_or_changed_axis_does_not_produce_zero_delta():
    comp = SiteComparison(dict(rows=[_row(issue="지형 결측")]), _project())
    project = _project()
    assert "편집 전 지형 결측" in comp.at(_row(), project)[0]["status"]
    for key in ("vertical_datum", "horizontal_crs", "length_unit"):
        assert "변경" in comp.at(_row(), project | {key: "기타"})[0]["status"]
    project["axis"]["end"][1] = 1
    info, old = comp.at(_row(), project)
    assert old is None and info["axis_changed"] and "기선" in info["status"]


def test_road_display_width_does_not_change_clipped_metrics_or_match_a_different_face():
    comp = Comparison(dict(sections=[_row()]))
    data = _row(right=3, level=9.5)
    metrics, paths = comp.at(data, "본선", "before")
    full, outer = comp.at(data, "본선", "before", full_width=True)
    assert metrics == full
    assert full["area_width_m"] == 4 and full["delta_cut_m2"] == -2
    assert paths["design"][-1][0] == outer["ref_design"][-1][0] == 2
    assert outer["design"][-1][0] == 3
    info, paths = comp.at(_row(face="before"), "본선", "before")
    assert not paths and "직전·직후" in info["status"]


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    pytest.importorskip("qtawesome")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_site_graph_recalculates_switches_and_clears_without_stale_values(app):
    from kpg.design_document import Document
    from kpg.design_site_widgets import SiteViews

    doc = Document(EXAMPLE / "site.json")
    edit = deepcopy(doc.initial)
    edit.project["blocks"][0]["elevation_m"] += .2
    current = doc.preview(edit)
    view = SiteViews()
    try:
        view.set_comparison(doc.baseline, doc.initial.project)
        view.set_data(current, edit.project, 2)
        assert view._overlay["design_peak_dz_m"] == pytest.approx(.2)
        assert "전폭 절토" in view.toolTip() and "계획 +0.200" in view.toolTip()
        for size in ((410, 360), (810, 680)):
            view.resize(*size)
            view.show()
            app.processEvents()
            assert not view.grab().isNull()
        view.select(len(current["rows"])-1)
        assert view._overlay["full_delta_fill_m2"] == 0  # 다른 블록
        view.overlay_mode.setCurrentIndex(0)
        assert not view._overlay and view._previous is None
        view.overlay_mode.setCurrentIndex(1)
        edit.project["axis"]["start"][0] -= 1
        view.set_data(doc.preview(edit), edit.project, 0)
        assert view._previous is None and "기선" in view.toolTip()
        assert not view.grab().isNull()
        view.clear()
        assert not view.toolTip() and not view._overlay and not view.overlay_mode.isEnabled()
        view.set_data(doc.baseline, doc.initial.project, 1)
        assert view._overlay["full_delta_cut_m2"] == 0
    finally:
        view.close()


def test_road_graph_visibility_and_original_basis(app):
    from kpg.design_document import Document
    from kpg.design_views import DesignViews

    doc = Document(EXAMPLE / "road_edit.json")
    edit = deepcopy(doc.initial)
    edit.project["profile"][1]["elevation_m"] += .3
    view = DesignViews()
    try:
        view.set_comparison(doc.baseline)
        view.set_data(doc.preview(edit), edit.alignment, edit.project, 7)
        view.overlay_mode.setCurrentIndex(1)
        assert [dashed for _, _, _, dashed in view._cross] == [True, False, True, False]
        assert "현재 - 편집 전" in view.toolTip() and "원지반" in view.toolTip()
        assert view._overlay["design_peak_dz_m"] > 0
        assert "현재 토공선" in view.toolTip()
        assert not view.grab().isNull()
        view.overlay_mode.setCurrentIndex(0)
        assert not view.toolTip() and view._anchors(2)
    finally:
        view.close()
