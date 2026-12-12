"""Qt의 좌표 변환, 대화상자 보호와 편집 기록 재사용을 합성 정사사진으로 검사한다."""
from time import monotonic, sleep

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("rasterio")
pytest.importorskip("qtawesome")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from kpg.ortho_edit import OrthoDialog
from kpg.ortho_model import State, export, load
from test_ortho_model import FEATURES, fixture_raster


def wait_for(d):
    end = monotonic()+15
    while d.job or d.view and not d.view.tile:
        QApplication.processEvents()
        sleep(.005)
        assert monotonic() < end
    QApplication.processEvents()


@pytest.fixture
def dialog(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: errors.append(text))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    path = fixture_raster(tmp_path / "정사 사진.tif", width=800, height=600)
    d = OrthoDialog(None, path)
    d.resize(1140, 756)
    d.show()
    d.activateWindow()
    wait_for(d)
    assert not errors
    yield d
    wait_for(d)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    d.close()
    d.deleteLater()
    app.processEvents()
    assert not errors


def click(d, *points):
    for pt in points:
        QTest.mouseClick(d.view, Qt.MouseButton.LeftButton, pos=d.view.screen(pt).toPoint())
        QApplication.processEvents()


def drag(d, start, end, button=Qt.MouseButton.LeftButton):
    QApplication.processEvents()
    v = d.view
    a, b = v.screen(start).toPoint(), v.screen(end).toPoint()
    QTest.mousePress(v, button, pos=a)
    QTest.mouseMove(v, pos=b, delay=1)
    QApplication.processEvents()
    if v._drag and v._drag[0] == "vertex":
        assert v.screen(end).toPoint() == b
        assert v.pixel(b.toPointF()) == pytest.approx(end, abs=.500001 / v.scale)
    QTest.mouseRelease(v, button, pos=b)
    QApplication.processEvents()


def test_add_reposition_reclassify_and_delete(dialog):
    d = dialog
    d.tools["point"].click()
    d.layer.setCurrentText("도로 시설")
    click(d, (150, 130))
    feat, = d.state.features
    # QTest는 정수 화면 좌표로 클릭한다. 화면 반 픽셀을 원본 영상 단위로 환산한다.
    assert feat.layer == "도로 시설"
    assert feat.vertices[0] == pytest.approx((150, 130), abs=.500001 / d.view.scale)
    assert "E " in d.detail.text() and "N " in d.detail.text()
    d.tools["pan"].click()
    drag(d, feat.vertices[0], (190, 180))
    assert d.state.features[0].vertices[0] == pytest.approx((190, 180), abs=.500001 / d.view.scale)
    QTest.keyClick(d.view, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert d.state.features == (feat,)
    QTest.keyClick(d.view, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert d.state.features != (feat,)
    d.layer.setCurrentText("관측점")
    d.assign.click()
    assert d.state.features[0].layer == "관측점"
    d.visible.click()
    assert "관측점" in d.view.hidden and "숨김" in d.objects.item(0).text()
    d.visible.click()
    assert not d.view.hidden
    QTest.keyClick(d.view, Qt.Key.Key_Delete)
    assert d.state == State() and not d.remove.isEnabled()


def test_draft_keys_and_finish(dialog):
    d = dialog
    d.tools["line"].click()
    click(d, (100, 110), (150, 116))
    assert not d.save.isEnabled() and not d.tools["pan"].isEnabled()
    QTest.keyClick(d.view, Qt.Key.Key_Backspace)
    assert len(d.view.draft) == 1
    d.finish.click()
    assert not d.state.features and "두 곳" in d.note.text()
    QTest.keyClick(d.view, Qt.Key.Key_Escape)
    assert d.isVisible() and not d.view.draft and d.save.isEnabled()
    click(d, (100, 110), (112, 118))
    QTest.keyClick(d.view, Qt.Key.Key_Return)
    assert d.state.features[0].kind == "line" and "길이" in d.detail.text()
    d.tools["polygon"].click()
    click(d, (120, 50), (360, 50), (360, 300), (120, 300))
    d.finish.click()
    assert "면적" in d.detail.text() and "둘레" in d.detail.text()
    d.undo.click()
    assert len(d.state.features) == 1
    d.redo.click()
    assert len(d.state.features) == 2


def test_vertex_preview_follows_mouse_without_rescaling(dialog):
    from PySide6.QtGui import QImage, QPainter
    d = dialog
    d.tools["point"].click()
    click(d, (150, 130))
    d.tools["pan"].click()
    QApplication.processEvents()
    v = d.view
    start, end = v.screen((150, 130)).toPoint(), v.screen((305, 250)).toPoint()
    geometry = v.geometry()
    QTest.mousePress(v, Qt.MouseButton.LeftButton, pos=start)
    try:
        QTest.mouseMove(v, pos=end)
        QApplication.processEvents()
        assert geometry == v.geometry() and d.pointer.text()
        image = QImage(v.size(), QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            v._draw(painter, "point", d.state.features[0].vertices, selected=True)
        finally:
            painter.end()
        assert image.pixelColor(end).alpha() == 255 and image.pixelColor(start).alpha() == 0
    finally:
        QTest.mouseRelease(v, Qt.MouseButton.LeftButton, pos=end)
    assert d.state.features[0].vertices[0] == pytest.approx(v.pixel(end.toPointF()))


def test_zoom_and_crop_rejection(dialog):
    d = dialog
    anchor = d.view.screen((345, 213))
    d.view.magnify(1.8, anchor)
    assert d.view.pixel(anchor) == pytest.approx((345, 213))
    d.tools["point"].click()
    click(d, (300, 200))
    drag(d, (400, 300), (380, 315), Qt.MouseButton.RightButton)
    assert d.view.pixel(anchor) != pytest.approx((345, 213))
    d.view.fit()
    d.tools["crop"].click()
    drag(d, (120, 110), (230, 270))
    assert not d.state.crop and "영역 밖" in d.note.text()
    drag(d, (550, 410), (120, 110))
    assert d.state.crop == pytest.approx((120, 110, 550, 410), abs=1.)
    d.brightness.setValue(10)
    d.contrast.setValue(119)
    assert d.state.brightness == 10 and d.state.contrast == 119
    d.undo.click()
    assert d.contrast.value() == 100
    d.reset_crop.click()
    assert d.state.crop is None


def test_record_roundtrip_protect_unsaved(dialog, tmp_path, monkeypatch):
    d = dialog
    state = State(crop=(4, 6, 124, 116), brightness=10, features=FEATURES)
    path = export(d.source, state, tmp_path)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(path/"edits.json"), ""))
    d.reopen.click()
    assert d.state == d.saved == state
    d.brightness.setValue(14)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No)
    d.close()
    assert d.isVisible()
    d.reopen.click()
    assert d.state.brightness == 14 and d.saved == state
    d.visible.click()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    d.save.click()
    wait_for(d)
    assert d.output and d.output != path and not d.isVisible()
    assert load(d.source, d.output / "edits.json") == d.state
    assert (d.output / "edited.tif").is_file()
