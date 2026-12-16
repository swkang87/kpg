"""RP5에서 관찰한 수동값 유지, 계산 경계와 포장 공제를 합성 단면으로 확인한다."""
from copy import deepcopy

import pytest

from test_design_135 import road
from kpg import mass_scope as earthwork, road_mass
from kpg.mass_adjust import apply_edits
from kpg.report import sha256

pytestmark = pytest.mark.unit


@pytest.fixture
def flat(road, tmp_path):
    saved, _ = road.save(road.initial, tmp_path)
    folder = road_mass.from_history(saved, sha256(saved/"history.json"))
    result = road_mass.reopen(folder)
    return folder, result


def _manual(flat):
    folder, result = flat
    data = apply_edits(deepcopy(result["input"]), result["sections"],
                       {0: {"soil": 3.2}, 1: {"soil": 4.3}, 2: {"soil": 5.}}, "수동 시험")
    return data, road_mass.compute(data, folder/"input", {})


def test_scopes_and_preservation(flat):
    folder, record = flat
    data, before = _manual(flat)
    assert before["summaries"][0]["cut_m3"] == 84
    rows = before["sections"]
    for first, last, expected, total in [(1, 1, [3.2, 6, 5], 101), (0, 1, [6, 6, 5], 115),
                                         (0, 2, [6, 6, 6], 120)]:
        updated = earthwork.restore(data, rows, first, last)
        actual = road_mass.compute(updated, folder/"input", {})
        assert [r["area_m2"]["soil"] for r in actual["sections"]] == expected
        assert actual["summaries"][0]["cut_m3"] == total
        assert earthwork.restore_plan(data, rows, first, last)[2]["cut_m3"] == total
    with pytest.raises(ValueError, match="순서"):
        earthwork.restore(data, rows, 2, 1)
    assert road_mass.compute(data, folder/"input", {}) == before
    assert road_mass.reopen(folder) == record


def test_hold_soil_during_removal(flat):
    folder, _ = flat
    data, before = _manual(flat)
    held = earthwork.current(data, before["sections"], 1)
    rows = road_mass.compute(held, folder/"input", {})["sections"]
    after = earthwork.pavement(held, rows, 0, 2, (3, 3, .1))
    record = road_mass.compute(after, folder/"input", {})
    assert [r["area_m2"]["soil"] for r in record["sections"]] == [3.2, 6, 5]
    assert record["sections"][1]["auto_m2"]["soil"] == pytest.approx(5.4)
    assert record["summaries"][0]["cut_m3"] == 101
    assert record["summaries"][0]["waste_m3"] == pytest.approx(12)
    with pytest.raises(ValueError, match="없습니다"):
        earthwork.boundary(held, rows, 1, "right", None)


def test_limit_save_restore(flat, tmp_path):
    folder, record = flat
    data, before = _manual(flat)
    path = folder/"input/project.json"
    clipped = earthwork.boundary(data, before["sections"], 1, "right", 2)
    out, _ = road_mass.run(path, clipped, tmp_path, {path: sha256(path)})
    result = road_mass.reopen(out)
    mid = result["sections"][1]
    assert [mid["area_m2"]["soil"], mid["auto_m2"]["soil"]] == [4.3, 5.]
    assert mid["design"][-1][0] == 2 and mid["surface"][-1][0] == mid["full_design"][-1][0] == 3
    assert mid["full_ground"][-1][0] == 3 and mid["ground"][-1][0] == 2
    assert result["summaries"][0]["cut_m3"] == 84
    updated = earthwork.restore(result["input"], result["sections"], 1, 1)
    changed = road_mass.compute(updated, out/"input", {})
    assert changed["summaries"][0]["cut_m3"] == 91
    assert [r["cut_m3"] for r in changed["sections"]] == [0, 41, 50]
    assert earthwork.boundary(clipped, result["sections"], 1, "right", None) == data
    assert road_mass.reopen(folder) == record


def test_limit_guard_and_sides(flat):
    folder, record = flat
    data, rows = record["input"], record["sections"]
    both = earthwork.boundary(data, rows, 1, "both", 1.75)
    assert road_mass.compute(both, folder/"input", {})["sections"][1]["cut_m2"] == 3.5
    for distance in (0, -1, float("inf"), float("nan"), 3.01, True):
        with pytest.raises(ValueError):
            road_mass.compute(earthwork.boundary(data, rows, 1, "left", distance), folder/"input", {})
    with pytest.raises(ValueError, match="토공선 밖"):
        road_mass.compute(earthwork.pavement(both, rows, 0, 2, (3, 3, .1)), folder/"input", {})
    with pytest.raises(ValueError, match="전후"):
        earthwork.boundary(data, rows[::-1], 1, "left", 2)


def test_removal_before_and_after(flat):
    folder, record = flat
    data, rows = record["input"], record["sections"]
    lowered = earthwork.pavement(data, rows, 0, 2, (3, 3, .1))
    cut = road_mass.compute(lowered, folder/"input", {})
    summary = cut["summaries"][0]
    assert summary["cut_m3"] == pytest.approx(108)
    assert summary["waste_m3"] == pytest.approx(12)
    assert summary["fill_m3"] == 0
    assert earthwork.pavement(lowered, rows, 0, 2, None) == data
    thru = road_mass.compute(earthwork.pavement(data, rows, 0, 2, (3, 3, 1.1)), folder/"input", {})
    assert thru["summaries"][0]["fill_m3"] == pytest.approx(12)
    assert thru["summaries"][0]["waste_m3"] == pytest.approx(132)
    with pytest.raises(ValueError, match="중복"):
        earthwork.pavement(dict(data, ground_state="post_demo"), rows, 0, 2, (3, 3, .1))
    with pytest.raises(ValueError):
        earthwork.pavement(data, rows, 1, 1, (0, 0, .1))
    assert record["summaries"][0]["cut_m3"] == 120


def test_release_slope_and_reapply_boundary(flat, tmp_path):
    folder, _ = flat
    data, _ = _manual(flat)
    data["survey_half_m"] = 6
    spec = data["templates"][data["template"]]
    spec["plan_edges"] = {side: dict(slope=dict(cut_hv=1.2, fill_hv=1.5, max_width_m=3))
                          for side in ("left", "right")}
    for station in data["stations"]:
        station["earthwork_limit"] = dict(left=3, right=3)

    def rows(data):
        return road_mass.compute(data, folder/"input", {})["sections"]

    assert rows(data)[1]["auto_m2"]["soil"] == 6
    narrow = earthwork.boundary(data, rows(data), 1, "right", 2)
    updated = earthwork.current(narrow, rows(narrow), 1)
    path = folder/"input/project.json"
    out, _ = road_mass.run(path, updated, tmp_path, {path: sha256(path)})
    saved = road_mass.reopen(out)
    assert [r["area_m2"]["soil"] for r in saved["sections"]] == [3.2, 5, 5]
    release = earthwork.boundary(saved["input"], saved["sections"], 1, "right", None)
    mid = rows(release)[1]
    assert mid["design"][-1][0] == pytest.approx(4.2)
    assert mid["area_m2"]["soil"] == 5 and mid["auto_m2"]["soil"] == pytest.approx(6.6)
    back = earthwork.boundary(release, rows(release), 1, "right", 3)
    assert rows(back)[1]["area_m2"]["soil"] == 5 and rows(back)[1]["auto_m2"]["soil"] == 6
    assert rows(earthwork.current(back, rows(back), 1))[1]["area_m2"]["soil"] == 6
    assert "hold_soil" not in rows(earthwork.restore(back, rows(back), 1, 1))[1]


def test_review_menu_and_shortcuts(flat):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from kpg.earthwork_dialog import Options
    from kpg.road_mass_review import MassReview
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    folder, record = flat
    view = MassReview(None, folder, record, record["sections"][1])
    view.show()
    view.activateWindow()
    view.table.setFocus()
    app.processEvents()
    try:
        assert view.earth_actions["current"].shortcut().toString() == "Shift+Enter"
        QTest.keyClick(view.table, Qt.Key_Return, Qt.ControlModifier)
        assert view.chart.compare and view.index == 1
        QTest.keyClick(view.table, Qt.Key_PageDown)
        assert view.index == 2 and view.chart.compare
        QTest.keyClick(view.table, Qt.Key_Escape)
        assert not view.chart.compare and view.isVisible()
        QTest.keyClick(view.table, Qt.Key_PageUp)
        box = Options(view, "boundary")
        box.distance.setText("2")
        box.sides["right"].click()
        box.finish()
        assert box.data["stations"][1]["earthwork_limit"] == dict(right=2)
        scope = Options(view, "range")
        scope.start.setCurrentIndex(2)
        assert not scope.ok.isEnabled()
        scope.reject()
        assert view.saved is None
        from test_design_132 import road as make_input, dialog
        form = dialog(make_input(folder.parent, [(10, 4.3)]))
        form.recalculate()
        assert form.changed()["stations"][1]["hold_soil"] is True
        form.restore_soil()
        assert not any(s.get("hold_soil") for s in form.changed().get("stations", []))
        form.deleteLater()
    finally:
        view.close()
        view.deleteLater()
        app.processEvents()
