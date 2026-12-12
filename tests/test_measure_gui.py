"""실제 Qt 입력 → 원본 선택 → 계산 → 도면과 프로젝트 → 기록 복원."""
from concurrent.futures import CancelledError
import json
from threading import Event

import laspy
import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from kpg import cloud_view
from kpg.measure_panel import ProfileDialog
from kpg.measure_record import Record
from test_cloud_lod import wait_for
from test_project_session import destination, gui
from tools.cloud_benchmark import generate


@pytest.fixture
def scene(gui, tmp_path, monkeypatch):
    monkeypatch.setenv("KPG_CLOUD_CACHE", str(tmp_path / "cache"))
    path = tmp_path / "합성 원본.las"
    generate(path, 160)
    gui.open_path(path)
    wait_for(gui)
    gui.cloud.top_view()
    gui.activateWindow()
    gui.cloud.setFocus()
    wait_for(gui)
    yield gui
    # 임시 프로젝트를 닫을 때 대화상자가 자동 검사 실행을 기다리지 않도록 한다.
    if gui.job:
        gui.stop_job()
        wait_for(gui)
    for entry in gui.session.project.entries:
        entry.measurements.clear()


BOX = [(60, 60), (100, 60), (100, 100), (60, 100)]


def click(win, points, *, right=False, wait=True):
    view = win.cloud
    rows = [y*160 + x for x, y in points]
    pixels = view.camera().project(win.data.cloud.index.overview.xyz[rows])
    for i, (x, y, _) in enumerate(pixels):
        button = Qt.MouseButton.RightButton if right and i == len(rows)-1 else Qt.MouseButton.LeftButton
        QTest.mouseClick(view, button, pos=QPoint(round(x), round(y)))
    if wait:
        wait_for(win)


def test_buttons_keyboard_and_distance(scene):
    w, m = scene, scene.measure
    w.pick_button.click()
    w.measure_button.click()
    assert not w.cloud.selecting and w.right.currentWidget() is m
    click(w, BOX[:2])
    assert m.result.horizontal == 4 and m.result.azimuth == 90
    assert len(m.records) == 1 and w.cloud.measure_complete
    m.copy.click()
    assert "수평거리\t4.000 m" in QApplication.clipboard().text()
    m.undo.click()
    assert not m.result and len(m.hits) == 1 and not m.export.isVisible()
    assert not m.remove.isEnabled() and m.history.currentIndex() == 0
    click(w, BOX[1:2])
    assert len(m.records) == 1
    w.pick_button.click()
    assert not m.mode and w.cloud.selecting
    w.a_clear.trigger()
    assert not w.cloud.selecting
    assert w.right.currentIndex() == 0


def test_area_rapid_clicks_enter_right_click_and_invalid_polygon(scene):
    w, m = scene, scene.measure
    m.actions["area"].trigger()
    click(w, BOX, wait=False)
    m.a_finish.trigger()
    wait_for(w)
    assert m.result.area == 16 and m.result.perimeter == 16
    click(w, [BOX[i] for i in (0, 2, 1, 3)], right=True)
    assert not m.result and "교차" in m.note.text()
    assert len(m.records) == 1
    m.reset.click()
    click(w, BOX, right=True)
    assert m.result.area == 16
    m.a_exit.trigger()
    assert not m.isVisible() and not w.cloud.measured_vertices


def test_pending_click_undo_and_switch(scene, monkeypatch):
    w, m = scene, scene.measure
    m.start("area")
    click(w, BOX[:2])
    started, stop = Event(), Event()
    original = cloud_view.pick

    def blocked(*args, cancel):
        started.set()
        stop.wait(5)
        return original(*args, cancel=cancel)

    monkeypatch.setattr(cloud_view, "pick", blocked)
    try:
        click(w, BOX[2:], wait=False)
        wait_for(w, started.is_set)
        m.a_undo.trigger()
        stop.set()
        wait_for(w)
        assert len(m.hits) == 3
        stop.clear()
        started.clear()
        click(w, BOX[3:], wait=False)
        wait_for(w, started.is_set)
        m.undo_last()
        assert len(m.hits) == 3
        m.start("distance")
    finally:
        stop.set()
    wait_for(w)
    assert m.mode == "distance" and not m.hits and not w.cloud.pending


def test_volume_and_project_recall(scene, monkeypatch, tmp_path):
    w, m = scene, scene.measure
    m.start("volume")
    click(w, BOX, right=True)
    assert m.record.auto_base and m.result.base_z == min(h.xyz[2] for h in m.hits)
    expected = m.result
    m.auto_base.setChecked(False)
    m.params["base_z"][1].setValue(50.)
    assert not m.result and not m.export.isVisible()
    m.run.click()
    wait_for(w)
    assert m.result.fill > 0 and m.result.cut == 0
    path = tmp_path / "저장 후 확인.kpg"
    destination(monkeypatch, path)
    assert w.session.save()
    entries = json.loads(path.read_text(encoding="utf8"))["entries"]
    assert len(entries[0]["measurements"]) == 2
    w.session.close()
    w.session.open(path)
    wait_for(w)
    m.start("area")
    m.recall(1)
    wait_for(w)
    assert m.mode == "volume" and m.auto_base.isChecked() and m.result == expected
    m.recall(2)
    wait_for(w)
    assert not m.auto_base.isChecked() and m.result.base_z == 50
    click(w, BOX, right=True)
    assert m.auto_base.isChecked() and m.result == expected
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    m.remove.click()
    assert len(m.records) == 1 and w.session.dirty and not m.hits


def test_profile_graph_export_and_change_source(scene, tmp_path, monkeypatch):
    w, m = scene, scene.measure
    m.start("profile")
    m.params["spacing"][1].setValue(2)
    click(w, BOX[:2])
    assert [p.station for p in m.result] == [None, 0., 2., 4.]
    m.graph.click()
    wait_for(w)
    graph = w.findChild(ProfileDialog)
    assert graph.chart.profile.station is None
    graph.next.click()
    assert graph.chart.profile.station == 0.
    graph.close()
    wait_for(w)
    target = tmp_path / "내보낸 자료"
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(target))
    m.export.click()
    wait_for(w)
    folder = next(target.iterdir())
    assert (folder / "profiles.dxf").is_file() and (folder / "profiles.csv").is_file()
    with w.data.cloud_file.open("ab") as io:
        io.write(b"file changed")
    m.export.click()
    assert not m.result and "변경" in w.status.text()
    assert len(list(target.iterdir())) == 1


def test_cancel_calculation_and_keep_editing(scene, monkeypatch):
    w, m = scene, scene.measure
    started = Event()

    def stop(self, index, hits, cancel):
        started.set()
        if cancel.wait(5):
            raise CancelledError
        pytest.fail("중단 신호가 전달되지 않았습니다")

    monkeypatch.setattr(Record, "calculate", stop)
    m.start("profile")
    click(w, BOX[:2], wait=False)
    wait_for(w, started.is_set)
    assert w.measuring and not m.isEnabled() and not w.a_open.isEnabled()
    w.stop_prepare.click()
    wait_for(w)
    assert m.isEnabled() and not m.records and len(m.hits) == 2 and m.run.isEnabled()
    assert "중단" in w.status.text()


def test_temporary_project_saving_or_canceling(scene, tmp_path, monkeypatch):
    w, m = scene, scene.measure
    m.start("distance")
    click(w, BOX[:2])
    buttons = QMessageBox.StandardButton
    answers = iter((buttons.Cancel, buttons.Yes, buttons.No))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: next(answers))
    assert not w.session.finish() and m.records
    destination(monkeypatch, tmp_path / "임시 기록.kpg")
    assert w.session.finish()
    assert (tmp_path / "임시 기록.kpg").is_file()
    w.session.close()
    path = tmp_path / "합성 원본.las"
    w.open_path(path)
    wait_for(w)
    m.start("distance")
    click(w, BOX[:2])
    w.session.close()
    assert w.data is None


def test_unreferenced_cloud_can_view_but_cannot_measure(scene, tmp_path):
    path = tmp_path / "좌표 미지정.las"
    points = laspy.create(point_format=3)
    points.x = np.arange(20)
    points.write(path)
    scene.open_path(path)
    wait_for(scene)
    scene.measure_button.click()
    assert "투영 좌표계" in scene.status.text()
    assert not scene.measure.mode and not scene.measure_button.isChecked()
    assert scene.a_pick.isEnabled()
