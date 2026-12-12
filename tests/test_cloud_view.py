"""합성 LAS와 LAZ로 점군을 읽고 화면의 색과 앞뒤 관계까지 검사한다."""
import laspy
import numpy as np
from pyproj import CRS
import pytest

from kpg.config import InputError

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kpg import cloud_view
from kpg.cloud_view import Cloud, CloudView, load_cloud


@pytest.mark.parametrize("extension, multiplier", [("las", 1), ("laz", 257)])
def test_read_color_precision_and_crs(tmp_path, extension, multiplier):
    path = tmp_path / f"합성 점군.{extension}"
    cloud = laspy.create(point_format=7, file_version="1.4")
    cloud.header.add_crs(CRS.from_epsg(32652))
    cloud.header.offsets = np.array([500000., 4000000., 0.])
    cloud.header.scales = np.full(3, 0.001)
    xyz = np.array([[500000.001, 4000000.005, -2], [500000.002, 4000000.007, 3]])
    rgb = np.array([[0, 190, 255], [77, 100, 235]], dtype=np.uint16)
    cloud.x, cloud.y, cloud.z = xyz.T
    cloud.red, cloud.green, cloud.blue = rgb.T * multiplier
    cloud.write(path)
    result = load_cloud(path)
    assert result.count == 2 and result.crs == "EPSG:32652"
    np.testing.assert_allclose(result.xyz, xyz, rtol=0, atol=1e-8)
    np.testing.assert_array_equal(result.rgb, rgb)


def test_stratified_sample_across_chunks(tmp_path, monkeypatch):
    monkeypatch.setenv("KPG_CLOUD_CACHE", str(tmp_path / "cache"))
    path = tmp_path / "sample.las"
    cloud = laspy.create(point_format=1)
    cloud.x = np.arange(300000)
    cloud.write(path)
    monkeypatch.setattr(cloud_view, "MAX_POINTS", 12)
    result = load_cloud(path)
    assert result.count == 300000 and result.xyz.shape == (12, 3)
    assert result.rgb is None and result.crs == "미지정"
    np.testing.assert_array_equal(result.xyz[:, 0] // 25000, np.arange(12))
    np.testing.assert_array_equal(result.xyz, load_cloud(path).xyz)


def test_empty_truncated_and_geographic_cloud(tmp_path):
    path = tmp_path / "broken.las"
    cloud = laspy.create(point_format=3)
    cloud.write(path)
    with pytest.raises(InputError, match="비어"):
        load_cloud(path)
    cloud.x = np.array([0., 1., 2.])
    cloud.write(path)
    assert load_cloud(path).rgb is None  # 색이 모두 0이면 높이로 표시
    path.write_bytes(path.read_bytes()[:-cloud.point_format.size])
    with pytest.raises(InputError, match="잘렸습니다"):
        load_cloud(path)
    cloud.header.add_crs(CRS.from_epsg(4326))
    cloud.write(path)
    with pytest.raises(InputError, match="투영 좌표계"):
        load_cloud(path)


def test_fit_can_recover_outliers_beyond_initial_view():
    points = np.zeros((20000, 2))
    points[0] = [-500, -100]
    points[-1] = [500, 900]
    low, high = cloud_view.framing_bounds(points, initial=True)
    assert low[0] > -500 and high[1] < 900
    low, high = cloud_view.framing_bounds(points, initial=False)
    np.testing.assert_array_equal(low, points[0])
    np.testing.assert_array_equal(high, points[-1])


def test_cloud_interaction_and_depth(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    view = CloudView()
    view.resize(400, 320)
    # 화면 중앙에는 같은 위치의 초록 점과 빨강 점이 있다. 위에서 보면 초록 점이 더 가깝다.
    xyz = np.array([[-1, -1, 0], [1, 1, 0], [0, 0, 2], [0, 0, 0]], dtype=float)
    rgb = np.array([[255, 255, 255], [0, 0, 255], [0, 255, 0], [255, 0, 0]], dtype=np.uint8)
    view.set_cloud(Cloud(4, xyz, "미지정", rgb))
    view.show()
    app.processEvents()
    view.top_view()

    def pixel(x, y):
        image = view.grab().toImage()
        ratio = image.devicePixelRatio()
        return image.pixelColor(round(x * ratio), round(y * ratio)).name()

    assert pixel(200, 160) == "#00ff00"
    assert pixel(344, 16) == "#0000ff"
    view.set_elevation(True)
    assert pixel(200, 160) != "#00ff00"
    view.set_elevation(False)
    view.zoom(2)
    assert pixel(344, 16) != "#0000ff"
    QTest.mousePress(view, Qt.MouseButton.RightButton, pos=QPoint(200, 160))
    QTest.mouseMove(view, QPoint(220, 140))
    QTest.mouseRelease(view, Qt.MouseButton.RightButton, pos=QPoint(220, 140))
    assert pixel(220, 140) == "#00ff00"
    view.fit()
    assert pixel(344, 16) == "#0000ff"
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=QPoint(200, 160))
    QTest.mouseMove(view, QPoint(240, 120))
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=QPoint(240, 120))
    assert pixel(344, 16) != "#0000ff"
    view.set_cloud(None)
    assert pixel(200, 160) == "#141c23"
    view.close()
