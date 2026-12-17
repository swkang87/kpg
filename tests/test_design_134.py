"""RP식 주창에서 종단 계획선을 바꾸지 않고 추가 지반 측점을 관리한다."""
from copy import deepcopy
import time

import pytest

from kpg import design_history, design_start, road_mass
from kpg.report import sha256

pytestmark = pytest.mark.unit


@pytest.fixture
def road(tmp_path):
    _, src = design_start.example(tmp_path)
    cfg = dict(name="직선", crs="합성", datum="합성", site=False, layer="", interval=10,
               left=3, right=3, cross=0, pavement=0, start_z=29, end_z=29, reverse=False,
               terrain=dict(kind="tin", max_edge_m=30, max_slope_deg=70),
               plan=dict(start_sta_m=0, ips=[dict(e_m=0, n_m=0), dict(e_m=20, n_m=0)]))
    return design_start.create(tmp_path, None, design_start.read_surface(src), cfg)


@pytest.mark.parametrize("extra", [[0], [20], [11, 11], [13, 12], [float("nan")], ["13"]])
def test_reject_invalid_stations(road, extra):
    state = deepcopy(road.initial)
    state.project["additional_stations_m"] = extra
    with pytest.raises(ValueError):
        road.preview(state)


def test_ground_rp_flow(road, tmp_path, monkeypatch):
    qt = pytest.importorskip("PySide6.QtWidgets")
    pytest.importorskip("qtawesome")
    from kpg.design_editor import DesignEditor
    from PySide6.QtCore import QSettings
    app = qt.QApplication.instance() or qt.QApplication([])
    monkeypatch.setattr("kpg.design_backup.location", lambda: tmp_path/"복구")
    monkeypatch.setattr("kpg.site_review_dialog.QSettings", lambda *args: QSettings(
        str(tmp_path/"test.ini"), QSettings.IniFormat))
    view = DesignEditor()

    def wait():
        deadline = time.monotonic()+45
        while view.timer.isActive() or view.job or view.pending:
            app.processEvents()
            time.sleep(.01)
            assert time.monotonic() < deadline
        app.processEvents()
        assert view.record is not None, view.notice.text()

    view._mount(road)
    view.show()
    app.processEvents()
    bar = view.road_bar
    profile = next(a.menu() for a in bar.menu.actions() if a.text().startswith("종단"))
    profile.actions()[0].trigger()
    assert view.views.focus_plot == 1 and view.form.currentWidget() == view.form.ground
    page = view.form.ground
    page.distance.setText("10")
    page.add.click()
    assert view.state == road.initial
    page.distance.setText("13")
    page.distance.returnPressed.emit()
    wait()
    assert view.state.project["profile"] == road.initial.project["profile"]
    assert [r["station_m"] for r in view.model.rows] == [0, 10, 13, 20]
    assert [r["cut_m3"] for r in view.model.rows][1:] == [60, 18, 42]
    assert bar.picker.currentText() == "13" and view.index == page.table.currentIndex().row() == 2
    assert view.record["cut_m3"] == 120 and not view.copy_error
    assert view.copies.restore(view.copies.entries()[0])[0] == view.state
    from PySide6.QtCore import QTimer
    QTimer.singleShot(0, lambda: app.activeModalWidget().apply.click())
    page.refresh.click()
    wait()
    assert view.state.project["additional_stations_m"] == [13]
    bar.modes[2].click()
    assert view.views._plot(1) is None and view.views._plot(2)
    bar.modes[None].click()
    assert view.views._plot(1) and view.views._plot(2)
    view.save_to(tmp_path)
    wait()
    folder = view.saved_folder
    assert folder and view.book.isEnabled(), view.notice.text()
    assert design_history.open_folder(folder)[1].project["additional_stations_m"] == [13]
    mass = road_mass.from_history(folder, sha256(folder/"history.json"))
    assert [r["cut_m3"] for r in road_mass.reopen(mass)["sections"]] == [0, 60, 18, 42]
    view.load(folder/"history.json")
    wait()
    assert view.state.project["additional_stations_m"] == [13]
    assert view.index == 2
    page = view.form.ground
    bar.show_view(4)
    QTimer.singleShot(0, lambda: app.activeModalWidget().reject())
    page.reset.click()
    assert view.state == view.saved
    QTimer.singleShot(0, lambda: app.activeModalWidget().apply.click())
    page.reset.click()
    wait()
    assert [r["station_m"] for r in view.model.rows] == [0, 10, 20]
    view.undo()
    wait()
    assert view.state == view.saved
    view.close()
