"""합성 표고 GeoTIFF로 검토 창의 클릭·끌기·결측·편집 이력과 재개를 검사한다."""
from time import monotonic, sleep

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
rasterio = pytest.importorskip("rasterio")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox

from kpg import surface_dialog
from kpg.report import sha256


def write(path, z=None, dx=1.):
    if z is None:
        z = np.tile(10. + np.arange(60)*.1, (35, 1))
    h, w = z.shape
    with rasterio.open(path, "w", driver="GTiff", count=1, dtype="float64", nodata=np.nan,
                       width=w, height=h, transform=rasterio.transform.from_origin(100, 200, dx, 1.),
                       crs="EPSG:5187") as ds:
        ds.write(z, 1)
    return path


def wait(d):
    end = monotonic()+45
    while d.job:
        QApplication.processEvents()
        sleep(.01)
        assert monotonic() < end
    QApplication.processEvents()


@pytest.fixture
def dialog(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    path = write(tmp_path / "원본 지형.tif")
    digest = sha256(path)
    d = surface_dialog.SurfaceDialog(None, path)
    d.warnings = warnings
    d.resize(1150, 815)
    d.show()
    d.activateWindow()
    wait(d)
    assert not warnings
    yield d
    wait(d)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    d.close()
    d.deleteLater()
    app.processEvents()
    assert not warnings
    assert sha256(path) == digest


def point(d, xy):
    return d.view.screen(d.source.xy(xy)).toPoint()


def click(d, *pixels):
    for xy in pixels:
        QTest.mouseClick(d.view, Qt.LeftButton, pos=point(d, xy))
        QApplication.processEvents()


def polygon(d, code="offset", value=1.):
    d.tools["polygon"].click()
    d.kind.setCurrentIndex(d.kind.findData(code))
    d.value.setValue(value)
    click(d, (18, 8), (33, 8), (33, 24), (18, 24))
    d.apply.click()
    wait(d)


def test_two_clicks_and_live_endpoint_drag_single_history_step(dialog):
    d = dialog
    assert not d.save.isEnabled()
    click(d, (5.5, 12.5))
    assert d.view.draft and not d.save.isEnabled() and not d.tools["pan"].isEnabled()
    click(d, (45.5, 12.5))
    assert d.state.section and d.profile.distance[-1] == pytest.approx(40., abs=.2)
    assert d.profile.after_grade[1] == pytest.approx(10.)
    previous = d.state
    start, target = d.view.screen(previous.section[1]).toPoint(), point(d, (52, 21))
    QTest.mousePress(d.view, Qt.LeftButton, pos=start)
    try:
        QTest.mouseMove(d.view, target)
        QApplication.processEvents()
        assert d.state == previous
        assert d.profile.distance[-1] > 45
    finally:
        QTest.mouseRelease(d.view, Qt.LeftButton, pos=target)
    assert len(d.past) == 2 and d.state != previous
    QTest.keyClick(d.view, Qt.Key_Z, Qt.ControlModifier)
    assert d.state == previous
    QTest.keyClick(d.view, Qt.Key_Y, Qt.ControlModifier)
    assert d.state != previous
    d.step.setValue(2.)
    assert d.state.step == 2 and d.profile.distance[1] == 2.
    QTest.mouseMove(d.chart, d.chart.rect().center())
    QApplication.processEvents()
    assert d.view.cursor_point is not None
    d.clear.click()
    assert d.profile is d.state.section is None


def test_3d_surface_picking_rotation_and_plan_roundtrip(dialog):
    d, v = dialog, dialog.view
    d.iso.click()
    d.exaggeration.setValue(1.5)
    QApplication.processEvents()
    assert v.is_3d and len(v._mesh) > 10
    xy = d.source.xy((24., 14.))
    assert v.world(v.screen(xy)) == pytest.approx(xy, abs=1e-6)
    assert v.world(QPoint(0, 0)) is None
    start, end = point(d, (6, 12)), point(d, (40, 12))
    QTest.mousePress(v, Qt.LeftButton, pos=start)
    QTest.mouseMove(v, end)
    QTest.mouseRelease(v, Qt.LeftButton, pos=end)
    assert d.profile.distance[-1] == pytest.approx(34., abs=.3)
    old = v.azimuth
    d.tools["pan"].click()
    QTest.mousePress(v, Qt.LeftButton, pos=start)
    QTest.mouseMove(v, end)
    QTest.mouseRelease(v, Qt.LeftButton, pos=end)
    assert v.azimuth != old and not v.grab().isNull()
    d.flat.click()
    v.magnify(2., QPoint(135, 95).toPointF())
    assert not v.is_3d and v.world(v.screen(xy)) == pytest.approx(xy)
    v.fit()
    assert v.zoom == 1.


def test_midpoint_drag_preserves_full_width_at_boundary(dialog):
    d = dialog
    d.center_line.click()
    start, end = d.view._middle().toPoint(), point(d, (43, 27))
    QTest.mousePress(d.view, Qt.LeftButton, pos=start)
    QTest.mouseMove(d.view, end)
    QTest.mouseRelease(d.view, Qt.LeftButton, pos=end)
    a, b = d.state.section
    assert d.source.pixel(a) == pytest.approx((0, 27), abs=.2)
    assert d.source.pixel(b) == pytest.approx((60, 27), abs=.2)
    assert d.profile.distance[-1] == 60


def test_masked_interior_breaks_profile_even_with_coarse_sampling(dialog):
    d = dialog
    d.center_line.click()
    d.step.setValue(35.)
    polygon(d, "mask")
    assert np.isnan(d.view.z[13, 20]) and np.isfinite(d.source.z[13, 20])
    assert np.isfinite(d.profile.after).all() and np.isnan(d.profile.after_grade[1])
    path = d.chart._lines()[0][0]
    assert sum(path.elementAt(i).isMoveTo() for i in range(path.elementCount())) == 2
    d.undo.click()
    wait(d)
    np.testing.assert_allclose(d.source.z, d.view.z)
    d.redo.click()
    wait(d)
    assert np.isnan(d.view.z[13, 20])
    d.iso.click()
    assert not d.grab().isNull()


def test_breakline_height_per_vertex_and_shortcuts(dialog):
    d = dialog
    d.tools["breakline"].click()
    d.value.setValue(50.)
    d.band.setValue(1.)
    click(d, (8.5, 10.5), (10, 12))
    QTest.keyClick(d.view, Qt.Key_Backspace)
    assert len(d.view.draft) == 1 and not d.apply.isEnabled()
    d.value.setValue(60.)
    click(d, (22.5, 10.5))
    QTest.keyClick(d.view, Qt.Key_Return)
    wait(d)
    line, = d.state.edits
    assert line.kind == "breakline" and line.vertices[-1][-1] == 60.
    assert d.view.z[10, 15] == pytest.approx(55., abs=.15)
    assert d.view.z[14, 15] == d.source.z[14, 15]
    click(d, (12, 10))
    QTest.keyClick(d.view, Qt.Key_Escape)
    assert not d.view.draft and d.isVisible() and d.save.isEnabled()


def test_plan_grid_validation_overlay_and_removal(dialog, monkeypatch, tmp_path):
    d = dialog
    d.center_line.click()
    path = write(tmp_path / "계획고.tif", dx=.5)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(path), ""))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("합성 기준", True))
    d.plan.click()
    wait(d)
    assert d.reference is None and "격자" in d.warnings.pop()
    write(path, d.source.z-1)
    d.plan.click()
    wait(d)
    np.testing.assert_allclose(d.profile.after - d.profile.design, 1.)
    assert len(d.chart.series) == 3 and d.state.datum == "합성 기준"
    d.drop_plan.click()
    assert d.reference is None and np.isnan(d.profile.design).all()


def test_edits_export_and_restoration(dialog, tmp_path, monkeypatch):
    d = dialog
    d.center_line.click()
    polygon(d, "flat", 23.)
    assert d.view.z[15, 20] == 23
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    d.save.click()
    wait(d)
    folder, state = d.output, d.state
    assert {"edits.csv", "edits.dxf", "edited.tif", "section.csv", "section.dxf", "surface.json"} <= {
        p.name for p in folder.iterdir()}
    d.undo.click()
    wait(d)
    assert d.state != state
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(folder / "surface.json"), ""))
    d.load.click()
    wait(d)
    assert not d.past and not d.future and d.state == state and d.view.z[15, 20] == 23
    d.save.click()
    wait(d)
    assert d.output != folder and (folder / "edited.tif").is_file()


def test_invalid_edit_does_not_corrupt_history_or_close(dialog, monkeypatch):
    d = dialog
    d.tools["polygon"].click()
    click(d, (5, 5), (10, 10), (5, 10), (10, 5))
    d.apply.click()
    assert not d.state.edits and d.view.draft and "교차" in d.note.text()
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.No)
    d.reject()
    assert d.isVisible()
    d.cancel.click()
    d.tools["section"].click()
    click(d, (3, 5), (3, 5))
    assert not d.state.edits and not d.state.section and "같습니다" in d.note.text()


def test_cancel_file_dialog(monkeypatch):
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: ("", ""))
    assert surface_dialog.launch(None) is None


def test_cancel_does_not_commit_partial_edit(dialog, monkeypatch):
    d = dialog

    def delayed(source, state, cancel):
        # 취소와 거의 동시에 계산이 끝나도 기존 지형과 작성 중인 꼭짓점이 유지되어야 한다.
        assert cancel.wait(10.)
        return np.full_like(source.z, 80.)

    monkeypatch.setattr(surface_dialog.model, "apply", delayed)
    d.tools["polygon"].click()
    click(d, (5, 5), (22, 5), (22, 15), (5, 15))
    d.apply.click()
    assert d.job is not None and not d.save.isEnabled()
    d.stop.click()
    wait(d)
    assert "중단" in d.note.text()
    assert not d.state.edits and len(d.view.draft) == 4 and not d.past
    np.testing.assert_equal(d.view.z, d.source.z)


def test_invalid_input_closes_without_edit(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = write(tmp_path / "빈 지형.tif", np.full((10, 15), np.nan))
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    d = surface_dialog.SurfaceDialog(None, path)
    d.show()
    wait(d)
    assert warnings and not d.isVisible() and d.output is None
    d.deleteLater()
    app.processEvents()
