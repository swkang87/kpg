"""실제 Qt 창에서 표본 교체와 원본 선택을 함께 검증한다."""
from threading import Event
import time

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kpg import cloud_view
from test_project_session import destination, gui
from tools.cloud_benchmark import generate


@pytest.fixture
def grid(tmp_path, monkeypatch):
    monkeypatch.setenv("KPG_CLOUD_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(cloud_view, "MAX_POINTS", 4000)
    path = tmp_path / "점군 표본.las"
    generate(path, 400)
    return path


def wait_for(win, condition=None):
    end = time.monotonic() + 30
    while time.monotonic() < end:
        QApplication.processEvents()
        ready = condition() if condition else not win.job and not win.cloud.pending
        if ready:
            assert not win.errors
            return
        time.sleep(0.01)
    pytest.fail(f"화면 조회 대기 시간 초과 {win.status.text()} {win.errors}")


def test_original_pick_and_focus(gui, grid):
    gui.open_path(grid)
    wait_for(gui)
    view = gui.cloud
    view.top_view()
    wait_for(gui)
    assert view.rendered_count == 4000
    # 격자 중앙부에서 전체 보기와 전역 표본 모두에 없는 번호를 고른다.
    base = gui.data.cloud.xyz
    seen = set(view._detail.points.ids)
    index = gui.data.cloud.index
    for number in range(80200, 80250):
        xyz = index.overview.xyz[number]
        if number not in seen and not (base == xyz).all(axis=1).any():
            break
    else:
        pytest.fail("두 표본에 모두 없는 점이 필요합니다")
    view.zoom(4)
    wait_for(gui)
    xy = view.camera().project([xyz])[0, :2]
    gui.a_pick.trigger()
    assert view.selecting and gui.a_clear.isEnabled()
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(*np.rint(xy).astype(int).tolist()))
    wait_for(gui)
    assert view.hit.id == number and view.hit.classification == index.overview.classification[number]
    assert gui.selection.isVisible() and f"#{number + 1:,}" in gui.selection.text()
    assert gui.a_copy.isEnabled()
    gui.a_copy.trigger()
    np.testing.assert_array_equal(list(map(float, QApplication.clipboard().text().split("\t"))), xyz)
    gui.a_focus.trigger()
    wait_for(gui)
    np.testing.assert_allclose(view.camera().project([xyz])[0, :2], [view.width()/2, view.height()/2])
    gui.a_clear.trigger()
    assert view.hit is None and not view.selecting and not gui.selection.isVisible()
    assert not gui.a_copy.isEnabled() and not gui.a_focus.isEnabled()


def test_zoom_resize_restore_and_reuse(gui, grid, tmp_path, monkeypatch):
    gui.open_path(grid)
    wait_for(gui)
    view = gui.cloud
    view.top_view()
    gui.sizes.actions()[3].trigger()
    view.zoom(35)
    gui.resize(1100, 720)
    wait_for(gui)
    assert 0 < view.rendered_count < 4000
    assert view.point_size == 4
    xyz = gui.data.cloud.index.overview.xyz
    x, y, _ = view.camera().project(xyz).T
    rows = np.flatnonzero((x >= 0) & (y >= 0) & (x < view.width()) & (y < view.height()))
    # 후보 페이지의 점 수가 많으면 영역 안도 표본일 수 있다.
    assert set(view._detail.points.ids) <= set(rows)
    assert "영역 표시" in gui.caption.text()
    project = tmp_path / "복원.kpg"
    destination(monkeypatch, project)
    assert gui.session.save()
    before = view.view_state()
    gui.session.close()
    assert not gui.a_pick.isEnabled()
    gui.session.open(project)
    wait_for(gui)
    assert view.view_state() == before and gui.data.cloud.index.reused
    assert "4 px" in gui.caption.text()


def test_late_pick_and_late_region_are_discarded(gui, grid, monkeypatch):
    gui.open_path(grid)
    wait_for(gui)
    started, cancelled = Event(), Event()

    def blocked(*args, cancel):
        started.set()
        if cancel.wait(10):
            cancelled.set()
        raise AssertionError("이전 시점에서 늦게 도착한 결과")

    view = gui.cloud
    monkeypatch.setattr(cloud_view, "pick", blocked)
    gui.pick_button.click()
    view.select_point(100, 100)
    wait_for(gui, started.is_set)
    view.zoom(2)
    wait_for(gui, cancelled.is_set)
    assert not view.hit and "취소" in gui.status.text()
    started.clear()
    cancelled.clear()
    monkeypatch.setattr(cloud_view, "visible", blocked)
    view.zoom(2)
    wait_for(gui, started.is_set)
    gui.session.close()
    wait_for(gui, cancelled.is_set)
    assert not view.pending and not view.selecting and not view.rendered_count
    assert not gui.data


def test_cancel_read_preserves_previous_view(gui, grid, tmp_path):
    gui.open_path(grid)
    wait_for(gui)
    first = gui.data
    another = tmp_path / "새 화면.las"
    generate(another, 101)
    gui.open_path(another)
    assert gui.reading and gui.stop_prepare.isVisible()
    gui.stop_prepare.click()
    wait_for(gui)
    assert gui.data is first and gui.session.current.path == grid
    assert "중단" in gui.status.text() and not gui.stop_prepare.isVisible()


def test_changed_file_never_supplies_cached_hit(gui, grid):
    gui.open_path(grid)
    wait_for(gui)
    gui.pick_button.click()
    xyz = gui.data.cloud.xyz[0]
    gui.cloud.select_point(*gui.cloud.camera().project([xyz])[0, :2])
    wait_for(gui)
    assert gui.cloud.hit is not None
    with grid.open("ab") as stream:
        stream.write(b"changed")
    QApplication.clipboard().setText("이전 값")
    gui.a_copy.trigger()
    assert gui.cloud.hit is None and "변경" in gui.status.text()
    assert QApplication.clipboard().text() == "이전 값"
    gui.cloud.select_point(100, 100)
    wait_for(gui)
    assert "변경" in gui.status.text()
    assert gui.cloud.hit is None and not gui.a_copy.isEnabled()
