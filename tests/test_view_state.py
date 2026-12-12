"""프로젝트를 다시 열 때 사진·정사사진·점군의 화면 위치를 복원한다."""
import json

import numpy as np
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication

from kpg.cloud_view import Cloud, CloudView
from kpg.imagery import ImageView


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def image():
    pixels = QImage(500, 400, QImage.Format.Format_RGB32)
    pixels.fill(0xFF987654)
    return pixels


def cloud():
    xyz = np.array([[-1, -1, 0], [1, 1, 0], [0, 0, 0]], dtype=float)
    colors = np.array([[255, 0, 0], [0, 0, 255], [0, 255, 0]], dtype=np.uint8)
    return Cloud(len(xyz), xyz, "미지정", colors)


def drag(widget, button):
    QTest.mousePress(widget, button, pos=QPoint(200, 160))
    QTest.mouseMove(widget, QPoint(230, 130))
    QTest.mouseRelease(widget, button, pos=QPoint(230, 130))


def test_cloud_rotation_pan_and_zoom_across_resize(app):
    view = CloudView()
    changes = QSignalSpy(view.view_changed)
    view.resize(400, 320)
    view.set_cloud(cloud())
    view.show()
    app.processEvents()
    assert changes.count() == 0
    view.top_view()
    top = view.view_state()
    drag(view, Qt.MouseButton.LeftButton)
    assert view.view_state()["yaw"] != top["yaw"]
    assert view.view_state()["pitch"] != top["pitch"]
    view.zoom(1.3)
    drag(view, Qt.MouseButton.RightButton)
    assert changes.count() >= 4
    state = json.loads(json.dumps(view.view_state(), allow_nan=False))
    assert state["zoom"] == 1.3
    view.close()

    other = CloudView()
    changes = QSignalSpy(other.view_changed)
    other.set_cloud(cloud())
    assert other.restore_view(state)
    other.resize(800, 640)
    other.show()
    app.processEvents()
    # 창을 두 배로 키우면 중심점의 화면상 이동량도 두 배다.
    rendered = other.grab().toImage()
    ratio = rendered.devicePixelRatio()
    assert rendered.pixelColor(round(460 * ratio), round(260 * ratio)).name() == "#00ff00"
    assert other.view_state() == state
    other.set_elevation(True)
    assert other.view_state() == state
    assert changes.count() == 0
    other.fit()
    assert changes.count() == 1 and other.view_state()["zoom"] == 1
    other.close()


def test_image_center_survives_hidden_tab_and_repeated_resize(app):
    view = ImageView()
    changes = QSignalSpy(view.view_changed)
    view.resize(400, 320)
    view.display(image())
    view.show()
    app.processEvents()
    assert changes.count() == 0
    view.zoom(3)
    assert view.view_state()["x"] == pytest.approx(0.5, abs=0.003)
    drag(view.viewport(), Qt.MouseButton.LeftButton)
    assert changes.count() >= 2
    state = json.loads(json.dumps(view.view_state(), allow_nan=False))
    assert state["zoom"] == 3 and state["x"] < 0.49 and state["y"] > 0.51
    view.close()

    other = ImageView()
    changes = QSignalSpy(other.view_changed)
    other.display(image())
    assert other.restore_view(state)
    other.show()
    for width, height in [(750, 600), (550, 670), (400, 320)] * 2:
        other.resize(width, height)
        app.processEvents()
        assert other.view_state() == state
        focus = QPointF(500 * state["x"], 400 * state["y"])
        screen = other.viewportTransform().map(focus)
        assert abs(screen.x() - width / 2) <= 1
        assert abs(screen.y() - height / 2) <= 1
    assert changes.count() == 0
    other.fit()
    assert changes.count() == 1
    assert other.view_state() == {"zoom": 1, "x": 0.5, "y": 0.5}
    other.close()


def test_zoom_at_pointer_and_pan_at_default_scale(app):
    view = ImageView()
    view.resize(400, 320)
    view.display(image())
    view.show()
    app.processEvents()
    anchor = QPointF(110, 120)
    point = view.viewportTransform().inverted()[0].map(anchor)
    view.zoom(2, anchor)
    assert (view.viewportTransform().map(point) - anchor).manhattanLength() <= 2
    view.close()

    points = CloudView()
    points.resize(400, 320)
    points.set_cloud(cloud())
    points.show()
    app.processEvents()
    drag(points, Qt.MouseButton.RightButton)
    state = points.view_state()
    assert state["zoom"] == 1 and state["x"] > 0 and state["y"] < 0
    points.resize(640, 480)
    app.processEvents()
    assert points.view_state() == state
    assert not points.restore_view(dict(state, x=1e6))
    points.close()


@pytest.mark.parametrize("kind", ["image", "cloud"])
def test_invalid_view_is_ignored_without_saving_or_partial_changes(app, kind):
    if kind == "cloud":
        view = CloudView()
        display, source = view.set_cloud, cloud()
    else:
        view = ImageView()
        display, source = view.display, image()
    display(source)
    state = view.view_state()
    changes = QSignalSpy(view.view_changed)
    for parameter in state:
        for value in (None, True, "1", float("nan"), float("inf"), -1e200, 10**500):
            bad = dict(state, zoom=2)
            bad[parameter] = value
            assert not view.restore_view(bad)
            assert view.view_state() == state
    for bad in (None, [], {}, {"zoom": 3}, dict(state, zoom=0)):
        assert not view.restore_view(bad)
    display(None)
    assert view.view_state() == {}
    assert not view.restore_view(state)
    assert changes.count() == 0
    view.close()
