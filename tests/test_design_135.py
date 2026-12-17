"""직접 입력 지반고의 두 적용 범위, 저장판과 시험 도로 교차 검산."""
from copy import deepcopy
import time

import pytest

from kpg import design_history, design_start, road_mass
from kpg.ground_levels import change_level
from kpg.report import sha256

pytestmark = pytest.mark.unit


@pytest.fixture
def road(tmp_path):
    _, src = design_start.example(tmp_path)
    cfg = dict(name="지반고", crs="합성", datum="합성", site=False, layer="", interval=10,
               left=3, right=3, cross=0, pavement=0, start_z=29, end_z=29, reverse=False,
               terrain=dict(kind="tin", max_edge_m=30, max_slope_deg=70),
               plan=dict(start_sta_m=0, ips=[dict(e_m=0, n_m=0), dict(e_m=20, n_m=0)]))
    return design_start.create(tmp_path, None, design_start.read_surface(src), cfg)


@pytest.mark.parametrize("scope,edge,area,total", [
    ("section", 30.25, 7.5, 135), ("center", 30, 6.75, 127.5)])
def test_level_outputs_and_mass(road, tmp_path, scope, edge, area, total):
    base = road.baseline["sections"]
    state = change_level(road.initial, base[1], 30.25, scope)
    result = road.preview(state)
    row = result["sections"][1]
    assert row["ground_z_m"] == 30.25 and row["design_z_m"] == 29
    assert [row["ground"][i][1] for i in (0, -1)] == [edge, edge]
    assert row["cut_m2"] == pytest.approx(area)
    assert result["cut_m3"] == pytest.approx(total)
    assert base[1]["ground_z_m"] == 30 and "ground_levels" not in road.initial.project
    assert row["original_ground"] == base[1]["ground"]
    assert all(result["sections"][i]["ground"] == base[i]["ground"] for i in (0, 2))
    folder, _ = road.save(state, tmp_path)
    assert (folder/"output/ground_changes.csv").is_file()
    _, saved, opened, *_ = design_history.open_folder(folder)
    assert opened["sections"][1]["ground_source"] == "manual_"+scope
    assert saved.project["ground_levels"] == state.project["ground_levels"]
    assert opened["cut_m3"] == pytest.approx(total)
    mass = road_mass.from_history(folder, sha256(folder/"history.json"))
    rows = road_mass.reopen(mass)["sections"]
    assert rows[1]["ground_z_m"] == 30.25
    assert sum(r["cut_m3"] for r in rows) == pytest.approx(total)


def test_mixed_scope_reapply_and_restore(road):
    state = change_level(road.initial, road.baseline["sections"][1], 30.25)
    state = change_level(state, road.preview(state)["sections"][1], 30.5, "center")
    state = change_level(state, road.preview(state)["sections"][1], 30.75)
    for _ in range(2):
        row = road.preview(state)["sections"][1]
        assert row["ground"][0][1] == 30.5 and row["ground_z_m"] == 30.75
    state = change_level(state, road.preview(state)["sections"][0], 30.1)
    restored = change_level(state, row)
    assert [r["ground_z_m"] for r in road.preview(restored)["sections"]] == [30.1, 30, 30]


@pytest.mark.parametrize("change", ["axis", "duplicate", "nan", "missing", "scope", "terrain", "face"])
def test_level_guard(road, change):
    state = change_level(road.initial, road.baseline["sections"][1], 30.25)
    entry = state.project["ground_levels"][0]
    if change == "axis":
        state.alignment["ips"][0]["n_m"] += .1
    elif change == "duplicate":
        state.project["ground_levels"].append(deepcopy(entry))
    elif change == "nan":
        entry["elevation_m"] = float("nan")
    elif change == "missing":
        entry["station_m"] = 12
    elif change == "scope":
        entry["scope"] = "unknown"
    elif change == "terrain":
        entry["terrain_z_m"] += 1
    else:
        entry["face"] = "before"
    with pytest.raises(ValueError):
        road.preview(state)


def test_inline_ground_edit(road, tmp_path, monkeypatch):
    qt = pytest.importorskip("PySide6.QtWidgets")
    pytest.importorskip("qtawesome")
    from PySide6.QtCore import Qt, QSettings, QTimer
    from PySide6.QtTest import QTest
    from kpg.design_editor import DesignEditor
    app = qt.QApplication.instance() or qt.QApplication([])
    monkeypatch.setattr("kpg.design_backup.location", lambda: tmp_path / "복구")
    monkeypatch.setattr("kpg.site_review_dialog.QSettings", lambda *args: QSettings(
        str(tmp_path / "test.ini"), QSettings.IniFormat))
    view = DesignEditor()
    view._mount(road)
    view.resize(1024, 640)
    view.show()
    view.road_bar.show_view(4)
    app.processEvents()
    page = view.form.ground
    table = page.table
    assert page.distance.geometry().bottom() < table.y()
    assert page.restore.y() > table.geometry().bottom()
    assert view.notice.width() >= view.width() - 24

    def wait():
        deadline = time.monotonic()+25
        app.processEvents()
        while view.timer.isActive() or view.job or view.pending:
            app.processEvents()
            time.sleep(.01)
            assert time.monotonic() < deadline
        app.processEvents()
        assert view.record, view.notice.text()

    def edit(i, value, key=Qt.Key_Return):
        view.activateWindow()
        app.processEvents()
        index = page.data.index(i, 1)
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=table.visualRect(index).center())
        field, = [w for w in table.findChildren(qt.QLineEdit) if w.isVisible()]
        QTest.keyClicks(field, value)
        QTest.keyClick(field, key)
        wait()

    prompts = []
    timer = QTimer()
    def confirm():
        modal = app.activeModalWidget()
        if modal and modal.windowTitle() == "지반고 변경":
            prompts.append(modal)
            if len(prompts) == 2:
                QTest.mouseClick(modal.findChild(qt.QDialogButtonBox).buttons()[0], Qt.LeftButton)
            else:
                modal.reject()
    timer.timeout.connect(confirm)
    timer.start(40)
    edit(1, "35", Qt.Key_Escape)
    edit(1, "35")
    edit(1, "bad")
    assert len(prompts) == 1
    assert view.state == road.initial
    edit(1, "30.25")
    timer.stop()
    assert len(prompts) == 2
    monkeypatch.setattr(page, "choose_scope", lambda *args: "section")
    assert view.index == 2 and table.currentIndex().column() == 0
    assert page.data.index(1, 2).data() == "직접"
    assert page.data.index(1, 1).data(Qt.ToolTipRole).endswith("+0.250 m")
    assert view.record["cut_m3"] == 135
    assert not view.copy_error and view.copies.restore(view.copies.entries()[0])[0] == view.state
    edit(2, "30.10")
    assert page.data.rowCount() == 3 and view.index == 2
    view.undo()
    wait()
    QTimer.singleShot(0, lambda: app.activeModalWidget().reject())
    page.refresh.click()
    wait()
    assert view.record["cut_m3"] == 135
    view.select(1)
    assert page.restore.isEnabled()
    monkeypatch.setattr(qt.QMessageBox, "question", lambda *args: qt.QMessageBox.Yes)
    page.restore.click()
    wait()
    assert view.state == road.initial and view.record["cut_m3"] == 120
    view.close()
    app.processEvents()


def test_manual_extra_held_across_regeneration(road):
    state = deepcopy(road.initial)
    state.project["additional_stations_m"] = [13]
    state = change_level(state, road.preview(state)["sections"][2], 31.)
    assert road.preview(state)["sections"][2]["ground_z_m"] == 31
    del state.project["additional_stations_m"]
    with pytest.raises(ValueError, match="측점"):
        road.preview(state)
