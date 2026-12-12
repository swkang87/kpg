"""합성 ODX 원본 점 하나를 읽어 정렬 사진 두 장에 연결하는 Qt 동작 검증."""
from concurrent.futures import CancelledError
from dataclasses import replace
from shutil import copytree
from time import monotonic, sleep

import laspy
from pyproj import CRS
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")
pytest.importorskip("scipy")
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kpg import photo_link as ui
from kpg.cloud_index import open_index
from kpg.cloud_query import nearest
from kpg.engine import CLOUD
from test_cloud_lod import wait_for
from test_coverage import demo
from test_project_session import gui


def wait(dialog):
    end = monotonic() + 20
    while dialog.job is not None and monotonic() < end:
        QApplication.processEvents()
        sleep(.01)
    assert dialog.job is None
    QApplication.processEvents()


def selected(path, cache):
    index = open_index(path, cache_dir=cache)
    return index, nearest(index, 500000, 6, 1.)


@pytest.fixture
def dialog(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    source = demo(tmp_path / "합성 처리")
    w = ui.PhotoLinkDialog(None, *selected(source / CLOUD, tmp_path / "색인"), source)
    w.show()
    wait(w)
    yield w, source
    w.interrupt()
    wait(w)
    w.close()
    w.deleteLater()
    app.processEvents()


def test_projection_zoom_pan_pixels_and_selection(dialog):
    w, _ = dialog
    assert len(w.tiles) == w.items.count() == 2, w.status.text()
    assert w.layout_count.currentData() == 2
    assert {c.image for c in w.candidates} == {"가.JPG", "나.jpg"}
    tile, other = w.tiles
    assert tile.selected and not other.selected
    c = other.candidate
    assert other.image.width() == c.width and other.image.height() == c.height
    assert other.screen(c.x, c.y) == other.frame.center()
    w.fit.click()
    origin = other.screen(-.5, -.5)
    assert (other.screen(0., 0.) - origin).x() == pytest.approx(.5 * other.scale)
    anchor = other.screen(c.x, c.y)
    other.magnify(1.5, anchor)
    assert (other.screen(c.x, c.y) - anchor).manhattanLength() < 1e-6
    w.reset.click()
    start = other.frame.center().toPoint()
    delta = QPoint(10, -6)
    QTest.mousePress(other, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(other, start+delta)
    QTest.mouseRelease(other, Qt.MouseButton.LeftButton, pos=start+delta)
    assert w.items.currentRow() == 1 and other.selected and not tile.selected
    assert (other.screen(c.x, c.y) - other.frame.center()).toPoint() == delta
    assert tile.screen(tile.candidate.x, tile.candidate.y) == tile.frame.center()
    w.cross.click()
    assert all(not t.crosshair for t in w.tiles)
    w.reset.click()
    assert other.scale == 1 and other.screen(c.x, c.y) == other.frame.center()


def test_paging_reload_and_invalidated_photo(dialog):
    w, _ = dialog
    w.layout_count.setCurrentIndex(0)
    wait(w)
    assert len(w.tiles) == 1 and not w.prev.isEnabled() and w.next.isEnabled()
    w.next.click()
    wait(w)
    assert w.tiles[0].candidate == w.candidates[1] and not w.next.isEnabled()
    w.candidates[0].path.unlink()
    w.prev.click()
    wait(w)
    assert not w.tiles and not w.candidates and "변경" in w.status.text()


def test_external_folder_identity_and_unverified_warning(dialog, tmp_path):
    w, source = dialog
    folder = copytree(source / "images", tmp_path / "사진 원본")
    w.photos.setText(str(folder))
    assert not w.tiles and not w.candidates and not w.tools.isEnabled()
    with (folder / "가.JPG").open("ab") as f:
        f.write(b"other")
    w.find_button.click()
    wait(w)
    assert [c.image for c in w.candidates] == ["나.jpg"]
    assert "SHA-256" in w.warnings.toPlainText()
    (source / "images").rename(source / "옮겨진 사본")
    w.find_button.click()
    wait(w)
    assert len(w.tiles) == 2 and not any(c.verified for c in w.candidates)
    assert "이름과 크기" in w.status.text()
    w.photos.clear()
    w.find_button.click()
    wait(w)
    assert not w.tiles and "표시할 사진이 없습니다" in w.status.text()
    w.source.clear()
    w.find_button.click()
    assert "처리 폴더" in w.status.text() and not w.warnings.toPlainText()


@pytest.mark.parametrize("case", ["same", "height", "crs"])
def test_external_cloud_must_match_project_crs_and_location(dialog, tmp_path, case):
    w, source = dialog
    cloud = laspy.read(source / CLOUD)
    if case == "height":
        cloud.Z += 1
    if case == "crs":
        cloud.header.add_crs(CRS.from_epsg(5187))
    other = tmp_path / "별도 사본.laz"
    cloud.write(other)
    w.index, w.hit = selected(other, tmp_path / "별도 색인")
    w.find_button.click()
    wait(w)
    if case == "same":
        assert len(w.tiles) == 2
    else:
        assert not w.tiles
        assert ("좌표계" if case == "crs" else "같은 동·북·높이") in w.status.text()


def test_hit_and_stale_source(dialog):
    w, source = dialog
    hit = w.hit
    w.hit = replace(hit, xyz=(0., 0., 0.))
    w.find_button.click()
    wait(w)
    assert not w.tiles and "원본의 좌표" in w.status.text()
    w.hit = hit
    with (source / CLOUD).open("ab") as stream:
        stream.write(b"changed")
    w.find_button.click()
    wait(w)
    assert not w.tiles and "실패" in w.status.text()


def test_close_while_searching_stops_job_and_keeps_dialog(dialog, monkeypatch):
    w, _ = dialog

    def slow(*args):
        assert args[-1].cancel.wait(5)
        raise CancelledError

    monkeypatch.setattr(ui, "_find", slow)
    w.find_button.click()
    assert w.job is not None
    w.close()
    wait(w)
    assert "중단" in w.status.text() and w.isVisible() and w.find_button.isEnabled()
    assert not w.tiles and not w.candidates


def test_desktop_selection_uses_project_and_does_not_write(gui, tmp_path, monkeypatch):
    source = demo(tmp_path / "처리 폴더")
    before = {p: p.read_bytes() for p in source.rglob("*") if p.is_file()}
    opened = []

    def inspect(w):
        w.show()
        wait(w)
        opened.append((w.source.text(), w.hit.id, len(w.tiles)))
        w.close()

    monkeypatch.setattr(ui.PhotoLinkDialog, "exec", inspect)
    gui.open_path(source / CLOUD)
    wait_for(gui)
    assert not gui.a_photo_link.isEnabled() and not gui.link_photo.isEnabled()
    index = gui.data.cloud.index
    point = nearest(index, 500000, 6, 1.)
    gui.a_pick.trigger()
    # 탭을 열면서 지연된 크기 변경을 먼저 반영한 뒤 실제 표시 좌표를 얻는다.
    gui.cloud.top_view()
    wait_for(gui)
    QApplication.processEvents()
    gui.cloud.select_point(*gui.cloud.camera().project([point.xyz])[0, :2])
    wait_for(gui)
    assert gui.a_photo_link.isEnabled() and gui.link_photo.isEnabled(), gui.status.text()
    assert gui.a_photo_link.shortcut().toString() == "Shift+I"
    gui.link_photo.click()
    assert opened == [(str(source), point.id, 2)]
    assert {p: p.read_bytes() for p in source.rglob("*") if p.is_file()} == before
    gui.a_clear.trigger()
    assert not gui.a_photo_link.isEnabled() and not gui.link_photo.isEnabled()
