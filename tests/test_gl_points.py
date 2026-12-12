"""OpenGL이 없는 환경에서는 CPU 대체 동작, 있는 환경에서는 실제 화면 화소까지 확인한다."""
import os

import numpy as np
import pytest

from kpg import gl_points
from kpg.gl_points import PointsRenderer


@pytest.fixture
def points():
    # 같은 화소의 세 점 중 두 번째 점이 앞이다. 양쪽 모서리와 화면 밖에도 점을 둔다.
    xyz = np.array([[0, 0, 1], [0, 0, 2], [0, 0, -1], [5, -4, 7], [-5, 3, -4],
                    [-8, -8, 3], [8, 6, -3], [-9, 2, 5]], dtype=np.float32)
    colors = np.array([0xFFFF0000, 0xFF0066AB, 0xFFABCDEF, 0xFF123456, 0xFF8A7C6E,
                       0xFFED0B87, 0xFF2A8E0C, 0xFFFFFFFF], dtype=np.uint32)
    return xyz, colors


def test_missing_opengl_library_is_optional(monkeypatch, points):
    monkeypatch.setattr(gl_points, "QtOpenGL", None)
    renderer = PointsRenderer()
    assert renderer.render(*points, np.eye(3), None, 1, 10, 20) is None
    assert "OpenGL" in renderer.reason
    renderer.close()
    renderer.close()


def test_driver_error_disables_repeated_attempts(monkeypatch, points):
    starts = []

    def unsupported():
        starts.append(True)
        raise RuntimeError("지원하지 않는 드라이버")

    renderer = PointsRenderer()
    monkeypatch.setattr(renderer, "_start", unsupported)
    for _ in range(3):
        assert renderer.render(*points, np.eye(3), None, 1, 30, 20) is None
    assert len(starts) == 1
    assert renderer.reason == "지원하지 않는 드라이버"


def test_only_changed_arrays_are_uploaded(monkeypatch, points):
    renderer = PointsRenderer()
    uploads = []
    monkeypatch.setattr(renderer, "_upload", lambda i, data: uploads.append(i))
    xyz, colors = points
    renderer._update_buffers(xyz, colors)
    renderer._update_buffers(xyz, colors)
    assert uploads == [0, 1]
    changed = colors[::-1].copy()
    renderer._update_buffers(xyz, changed)
    assert uploads == [0, 1, 1]
    renderer._update_buffers(xyz.copy(), changed)
    assert uploads == [0, 1, 1, 0]
    with pytest.raises(ValueError):
        renderer._update_buffers(xyz, changed[:-1])
    renderer.close()
    assert renderer._xyz is None and renderer._colors is None


def test_opengl_or_headless_fallback(monkeypatch, points):
    widgets = pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QImage

    from kpg.cloud_view import rasterize, view_axes

    if "QT_QPA_PLATFORM" not in os.environ:
        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = widgets.QApplication.instance() or widgets.QApplication([])
    renderer = PointsRenderer()
    xyz, colors = points
    args = (xyz, colors, np.eye(3, dtype=np.float32), QPointF(8, 8), 1, 17, 15)
    if app.platformName() in ("offscreen", "minimal") or gl_points.QtOpenGL is None:
        assert renderer.render(*args) is None and renderer.reason
        return

    def draw(values, size=2):
        image = renderer.render(*values, point_size=size)
        assert image is not None and renderer.renderer, renderer.reason
        image = image.convertToFormat(QImage.Format.Format_ARGB32)
        return np.frombuffer(image.constBits(), dtype=np.uint32).reshape(image.height(), image.width()).copy()

    def compare(values, size=2):
        np.testing.assert_array_equal(draw(values, size), rasterize(*values, point_size=size))

    try:
        compare(args)
        # 회전·이동·확대, 화면과 점 크기 변경에는 배열 전송이 필요 없다.
        with monkeypatch.context() as patch:
            patch.setattr(renderer, "_upload", lambda *_: pytest.fail("점군 재전송"))
            for size in range(1, 6):
                compare((xyz, colors, view_axes(-0.34, 0.98), QPointF(9, 12), 1.8, 27, 29), size)
        compare((xyz, colors[::-1].copy(), *args[2:]))
        single = (xyz[[0, 6, 7]], colors[[0, 6, 7]], *args[2:])
        for size in range(1, 6):
            expected = np.zeros((15, 17), dtype=np.uint32)
            expected[8:8 + size, 8:8 + size] = colors[0]
            expected[-1, -1] = colors[6]
            np.testing.assert_array_equal(draw(single, size), expected)
        renderer.close()
        compare(args)
    finally:
        renderer.close()
