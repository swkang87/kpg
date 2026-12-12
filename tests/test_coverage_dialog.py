"""실제 Qt 검수 창에 합성 ODX 프로젝트와 이전 결과를 연결한다."""
from concurrent.futures import CancelledError
from threading import Event
from time import monotonic, sleep

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")
pytest.importorskip("scipy")
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from kpg import coverage_dialog as ui
from test_coverage import TOP, demo


def wait(dialog):
    end = monotonic() + 20
    while dialog.job is not None and monotonic() < end:
        QApplication.processEvents()
        sleep(.01)
    assert dialog.job is None
    QApplication.processEvents()


@pytest.fixture
def dialog(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    source = demo(tmp_path / "합성 처리")
    w = ui.CoverageDialog(None, source)
    w.output.setText(str(tmp_path / "새 검수"))
    for key, value in dict(cell=1., min_views=2, min_density=1.).items():
        w.fields[key].setValue(value)
    w.show()
    app.processEvents()
    yield w, source
    w.interrupt()
    wait(w)
    w.close()
    w.deleteLater()
    app.processEvents()


def run(w):
    w.run_button.click()
    wait(w)
    assert w.report is not None, w.status.text()
    assert w.folder_button.isEnabled() and w.inspector.isEnabled()
    return w.report


def test_read_original_cells_photo_pick_and_diagnose_missing(dialog):
    w, source = dialog
    assert w.source.text() == str(source)
    report = run(w)
    assert [x.text() for x in w.metrics] == ["2 / 3", "1장", "1칸", "84칸", "2개"]
    assert report.options == dict(cell=1., min_views=2, min_density=1.)
    assert w.mode.currentIndex() == 0
    assert "검수 범위 밖" in report.sample(QPointF(.5, .5))
    assert "점 없음" in report.sample(QPointF(5.5, 5.5))
    assert "정사 공백" in report.sample(QPointF(8.5, 7.5))
    assert "중복 2장" in report.sample(QPointF(4.5, 6.5))
    assert report.maps[0].pixelColor(0, 0).alpha() == 0
    assert report.maps[1].pixelColor(5, 5).name() == ui.PALETTE[0]
    assert report.maps[2].pixelColor(8, 7).name() == ui.RISKS[5]
    pixel, angle = report.cameras[1]
    assert angle == 0
    QTest.mouseClick(w.view, Qt.MouseButton.LeftButton, pos=w.view.screen(pixel).toPoint())
    assert w.view.active == 1 and "나.jpg" in w.details.toPlainText()
    w.cameras.click()
    assert not w.view.photos
    w.group.setCurrentIndex(1)
    assert w.items.count() == 1
    assert "다.jpg" in w.details.toPlainText() and "Cannot align" in w.details.toPlainText()
    assert not w.focus_button.isEnabled()
    w.group.setCurrentIndex(3)
    assert w.items.count() >= 3
    assert any("log.json" in w.items.item(i).text() for i in range(w.items.count()))


def test_area_focus_pan_and_zoom_anchor(dialog):
    w, _ = dialog
    run(w)
    w.mode.setCurrentIndex(1)
    assert w.view.layer == 1
    w.group.setCurrentIndex(2)
    assert w.view.layer == 2 and w.items.count() == 2
    w.items.setCurrentRow(1)
    assert "점군 공백" in w.details.toPlainText()
    w.focus_button.click()
    view = w.view
    assert view.center == QPointF(5.5, 5.5) and view.zoom >= 3
    anchor = QPointF(100, 115)
    old = view.pixel(anchor)
    view.magnify(1.5, anchor)
    assert (old - view.pixel(anchor)).manhattanLength() < 1e-8
    before = QPointF(view.center)
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=QPoint(100, 100))
    QTest.mouseMove(view, QPoint(150, 115))
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=QPoint(150, 115))
    assert before != view.center
    view.fit()
    assert view.center == QPointF(6, 6) and view.zoom == 1


def test_open_previous_hash_check_and_failed_input_keeps_map(dialog, monkeypatch):
    w, source = dialog
    report = run(w)
    source.rename(source.parent / "원본 옮김")
    folder = report.folder
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(folder))
    w.previous.click()
    wait(w)
    assert w.report is not report and w.report.folder == folder
    old = w.report
    (folder / "photos.csv").write_text("changed")
    w.load_result(folder)
    wait(w)
    assert w.report is old and "실패" in w.status.text()
    w.run_button.click()
    wait(w)
    assert w.report is old and "이전 지도" in w.status.text()


def test_unknown_coverage_disables_overlay_but_keeps_density(dialog):
    w, source = dialog
    (source / TOP).unlink()
    result = run(w)
    assert not result.summary["estimated"]
    assert w.mode.currentIndex() == 1 and not w.mode.model().item(0).isEnabled()
    assert not result.cameras and not w.focus_button.isEnabled()
    assert "중복 미산정" in result.sample(QPointF(5, 5))
    assert "정렬 미확인" in w.details.toPlainText()
    assert "정렬 미확인 3장" in w.conditions.text()


def test_closing_during_run_requests_cancel_then_allows_retry(dialog, monkeypatch):
    w, _ = dialog
    started = Event()

    def slow(*args, cancel, **kwargs):
        started.set()
        assert cancel.wait(timeout=5)
        raise CancelledError

    monkeypatch.setattr(ui.field_tasks, "execute", slow)
    w.run_button.click()
    assert started.wait(timeout=3) and not w.header.isEnabled()
    w.close()
    wait(w)
    assert w.isVisible() and "중단" in w.status.text()
    assert w.run_button.isEnabled() and w.previous.isEnabled() and not w.report
    w.output.clear()
    w.run_button.click()
    assert not w.job and "지정" in w.status.text()
