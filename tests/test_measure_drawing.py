"""합성 좌표와 단면으로 측정 도형, 지반선의 끊김, 마우스 조회를 확인한다."""
import numpy as np
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, QSize
from PySide6.QtGui import QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kpg.cloud_query import Camera
from kpg.measure_drawing import ProfileChart, _runs, draw_measurement
from kpg.measure_sections import Profile


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def overlay(mode, points, complete=True):
    labels = []

    class Painter(QPainter):
        def drawText(self, *args):
            labels.append(args[-1])
            super().drawText(*args)

    image = QImage(320, 200, QImage.Format.Format_ARGB32)
    image.fill(0)
    camera = Camera(np.zeros(3), np.eye(3), (160, 100), 10, 320, 200)
    with Painter(image) as painter:
        before = painter.font(), painter.pen(), painter.brush(), painter.hasClipping()
        draw_measurement(painter, camera, points, mode, complete=complete)
        assert before == (painter.font(), painter.pen(), painter.brush(), painter.hasClipping())
    return image, labels


def test_slope_length_markers_and_centerline(app):
    points = [(-8, 0, 0), (8, 0, 12)]
    line, labels = overlay("distance", points)
    assert labels == ["1", "2", "20.000 m"]
    assert line.pixelColor(80, 103).alpha() > 0
    assert line.pixelColor(160, 100).name() == "#ffdc72"
    section, labels = overlay("profile", points)
    assert labels == ["1", "2"]
    assert section.pixelColor(160, 100).green() > section.pixelColor(160, 100).red()


@pytest.mark.parametrize("mode", ["area", "volume"])
def test_polygon_fill_and_horizontal_area_only_on_completion(app, mode):
    points = [(-10, -6, 1), (10, -6, 2), (10, 6, 8), (-10, 6, 3)]
    draft, labels = overlay(mode, points, complete=False)
    assert labels == ["1", "2", "3", "4"]
    filled, labels = overlay(mode, points)
    assert labels[-1] == "수평면적  240.000 ㎡"
    assert 0 < draft.pixelColor(160, 65).alpha() < filled.pixelColor(160, 65).alpha() < 255
    assert filled.pixelColor(30, 100).alpha() == 0
    points[0], points[1] = points[1], points[0]  # 자체 교차
    assert overlay(mode, points)[1] == ["1", "2", "3", "4"]


def test_clipping_keeps_only_visible_parts_and_avoids_label_collisions(app):
    section, labels = overlay("profile", [(-1e10, 0, 1), (1e10, 0, 2)])
    assert not labels
    assert all(section.pixelColor(x, 100).alpha() for x in (1, 160, 318))
    outside, labels = overlay("distance", [(-1e10, 0, 1), (-1e9, 0, 2)])
    assert not labels and not outside.pixelColor(0, 100).alpha()
    huge = [(-1e10, -1e10, 0), (1e10, -1e10, 0), (1e10, 1e10, 0), (-1e10, 1e10, 0)]
    polygon, _ = overlay("area", huge)
    assert 0 < polygon.pixelColor(5, 5).alpha() < 255
    assert overlay("profile", [(0, 0, 1), (0, 0, 2)])[1] == ["1", "2"]


def test_chart_uses_real_offsets_breaks_at_missing_height_and_caches_graph(app):
    chart = ProfileChart()
    assert chart.sizeHint() == QSize(780, 350)
    chart.resize(chart.sizeHint())
    offsets = np.array([-8., -1., 0., 0.4, 3., 12.])
    heights = np.array([3., 3., np.nan, 3., 5., 4.6])
    chart.set_profile(Profile(7.5, offsets, heights, np.array([3, 1, 0, 5, 4, 8])))
    chart.show()
    app.processEvents()
    x = chart._x
    assert (x[2] - x[0]) / (x[-1] - x[0]) == pytest.approx(8 / 20)
    image = chart.grab().toImage()
    ratio = image.devicePixelRatio()
    y = round(chart._y[1] * ratio)
    assert image.pixelColor(round(x[1] * ratio), y).green() > 200
    assert image.pixelColor(round(x[2] * ratio), y).green() < 200
    cache = chart._graph.cacheKey()
    for i in (1, 2, 3, 4):
        QTest.mouseMove(chart, QPoint(round(x[i]) + 1, 100))
        app.processEvents()
        assert chart._hover == i
        assert chart._graph.cacheKey() == cache
    QTest.mouseMove(chart, QPoint(5, 5))
    assert chart._hover is None
    chart.resize(420, 200)
    app.processEvents()
    assert chart._x[-1] < x[-1]
    assert np.isnan(heights[2])
    chart.close()


def test_chart_single_sample_and_empty_profiles(app):
    chart = ProfileChart()
    chart.resize(chart.minimumSize())
    chart.show()
    chart.set_profile(Profile(None, np.array([0.25]), np.array([2.]), np.array([4])))
    app.processEvents()
    assert chart._plot.contains(chart._x[0], chart._y[0])
    for profile in (Profile(0., np.arange(4), np.full(4, np.nan), np.zeros(4)), None):
        chart.set_profile(profile)
        app.processEvents()
        assert chart._plot is None and chart._hover is None
    chart.close()


def test_dense_chart_preserves_extrema_order_and_subpixel_gaps():
    x = np.linspace(0, 700, 500_000)
    y = np.zeros(len(x))
    y[10:13] = [12, np.nan, -9]
    runs = list(_runs(x, y))
    assert len(runs) == 2
    assert runs[0][-1] == 10
    assert runs[1][0] == 12
    indices = np.concatenate(runs)
    assert np.all(np.diff(indices) > 0)
    assert len(indices) <= 4 * 701
