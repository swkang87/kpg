"""합성 직선으로 횡단지반고, 개별 폭과 수량, 지형값 복원 범위를 검산한다."""
from copy import deepcopy

import pytest

from test_design_135 import road
from kpg import design_history, road_mass
from kpg.design_section import with_edit
from kpg.ground_levels import change_level, change_sides, side_points
from kpg.report import sha256

pytestmark = pytest.mark.unit


def test_cross_points_and_book(road, tmp_path):
    row = road.baseline["sections"][1]
    sides = dict(left=[[3, 30], [6, 30]], right=[[3, 30.2], [6, 30]])
    state = change_sides(road.initial, row, sides)
    changed = road.preview(state)
    assert changed["sections"][1]["ground"] == [[-3, 30], [0, 30], [3, 30.2]]
    assert changed["sections"][1]["original_ground"] == row["ground"]
    assert changed["sections"][1]["entered_ground"] == [[-6, 30], [-3, 30], [0, 30], [3, 30.2], [6, 30]]
    assert [s["cut_m2"] for s in changed["sections"]] == pytest.approx([6, 6.3, 6])
    assert changed["cut_m3"] == pytest.approx(123)
    assert side_points(changed["sections"][1]) == sides
    assert "ground_levels" not in road.initial.project
    # 우측 3 m를 2.5 m로 줄이면 지반고는 30 + 0.2 × 2.5 / 3 이다.
    narrow = with_edit(state, changed["sections"][1], {"right_width_m": 2.5})
    for src, total in ((state, 123), (narrow, 60+10*(5.5+2.5**2/30))):
        folder, _ = road.save(src, tmp_path)
        _, saved, record, *_ = design_history.open_folder(folder)
        assert record["cut_m3"] == pytest.approx(total)
        assert side_points(record["sections"][1]) == sides
        assert [s["right_width_m"] for s in record["sections"]] == [3, 2.5 if src is narrow else 3, 3]
        assert saved.project["templates"] == road.initial.project["templates"]
        derived = road_mass.from_history(folder, sha256(folder/"history.json"))
        rows = road_mass.reopen(derived)["sections"]
        assert sum(r["cut_m3"] for r in rows) == pytest.approx(total)
        assert all(not r["manual_m2"] for r in rows)
        assert "횡단 입력 범위" in (folder/"output/ground_changes.csv").read_text(encoding="utf-8-sig")


def test_cross_shift_restore(road):
    row = road.baseline["sections"][1]
    left = [[1., 30.5], [3., 30]]
    state = change_sides(road.initial, row, dict(left=left, right=[[3, 30]]))
    assert set(state.project["ground_levels"][0]["sides"]) == {"left"}
    assert road.preview(state)["cut_m3"] == pytest.approx(127.5)
    undo = change_sides(state, road.preview(state)["sections"][1], side_points(row))
    assert undo == road.initial
    for scope, target in (("center", 30.25), ("section", 30.5)):
        state = change_level(state, road.preview(state)["sections"][1], target, scope)
    changed = road.preview(state)["sections"][1]
    assert changed["ground"] == [[-3, 30.25], [-1, 30.75], [0, 30.5], [3, 30.25]]
    restored = change_sides(state, changed, side_points(changed, terrain=True))
    assert road.preview(restored)["sections"][1]["ground"] == [[-3, 30.25], [0, 30.5], [3, 30.25]]
    assert change_level(restored, road.preview(restored)["sections"][1]) == road.initial


@pytest.mark.parametrize("pairs", [[], [[-3, 30]], [[0, 30]], [[1, 30]], [[3, None]],
                                   [[3, 30], [3, 31]], [[3, 30], [2, 30]], [[3, float("inf")]]])
def test_cross_bad_side(road, pairs):
    with pytest.raises(ValueError):
        change_sides(road.initial, road.baseline["sections"][1], dict(left=pairs, right=[[3, 30]]))


def test_cross_no_shifted_axis_or_invalid_restore(road):
    state = change_sides(road.initial, road.baseline["sections"][1], dict(left=[[3, 30.1]], right=[[3, 30]]))
    for edit in ("position", "sides", "terrain_z_m"):
        wrong = deepcopy(state)
        entry = wrong.project["ground_levels"][0]
        if edit == "position":
            entry[edit][1] += .1
        elif edit == "sides":
            entry[edit]["left"][0][0] = -3
        else:
            entry[edit] += 1
        with pytest.raises(ValueError):
            road.preview(wrong)


def test_cross_editor_keys_and_cancel(road):
    qt = pytest.importorskip("PySide6.QtWidgets")
    pytest.importorskip("qtawesome")
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from types import SimpleNamespace
    from kpg.cross_ground_dialog import CrossGroundDialog
    app = qt.QApplication.instance() or qt.QApplication([])
    owner = qt.QWidget()
    owner.state, owner.index = road.initial, 1
    owner.model = SimpleNamespace(rows=road.baseline["sections"])
    view = CrossGroundDialog(owner)
    view.show()
    app.processEvents()
    table = view.table

    def type_value(i, j, value, key=Qt.Key_Return):
        pos = table.visualRect(view.model.index(i, j)).center()
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=pos)
        field, = [f for f in table.findChildren(qt.QLineEdit) if f.isVisible()]
        QTest.keyClicks(field, value)
        QTest.keyClick(field, key)
        app.processEvents()

    type_value(0, 5, "30.2")
    assert table.currentIndex().column() == 6
    assert view.model.index(0, 5).data() == "30.200"
    for j in (7, 4):
        QTest.keyClick(table, Qt.Key_Return)
        assert table.currentIndex().column() == j
    assert table.currentIndex().row() == 1
    type_value(1, 4, "6")
    view.next.click()
    assert view.index == 1 and "2행" in view.note.text()
    type_value(1, 5, "30")
    type_value(1, 5, "90", Qt.Key_Escape)
    assert view.model.index(1, 5).data() == "30.000"
    view.next.click()
    assert view.index == 2 and view.model.index(0, 5).data() == "30.000"
    view.prev.click()
    assert view.model.index(0, 5).data() == "30.200"
    assert road.preview(view.updated)["cut_m3"] == pytest.approx(123)
    view.reject()
    assert "ground_levels" not in owner.state.project
    owner.close()


def test_cross_drag_scope_and_undo(road, tmp_path, monkeypatch):
    qt = pytest.importorskip("PySide6.QtWidgets")
    pytest.importorskip("qtawesome")
    from PySide6.QtCore import QSettings
    from kpg.design_editor import DesignEditor
    from test_editor_flow import wait
    app = qt.QApplication.instance() or qt.QApplication([])
    monkeypatch.setattr("kpg.design_backup.location", lambda: tmp_path / "복구")
    monkeypatch.setattr("kpg.site_review_dialog.QSettings", lambda *args: QSettings(
        str(tmp_path / "test.ini"), QSettings.IniFormat))
    view = DesignEditor()
    view._mount(road)
    view.resize(1320, 755)
    view.show()
    wait(app, view)
    view.road_bar.show_view(2)
    view.select(1)
    view.views.widthMoved.emit("right", 2.5)
    wait(app, view)
    assert [r["right_width_m"] for r in view.model.rows] == [3, 2.5, 3]
    assert "개별" in view.road_bar.widths.text() and "2.500" in view.road_bar.widths.toolTip()
    assert view.record["cut_m3"] == 115
    view.next.click()
    assert "구간" in view.road_bar.widths.text()
    view.prev.click()
    assert view.index == 1 and view.record["sections"][1]["section_edit"] == {"right_width_m": 2.5}
    view.back.click()
    wait(app, view)
    assert view.state == road.initial and view.record["cut_m3"] == 120
    view.close()
    view.deleteLater()
