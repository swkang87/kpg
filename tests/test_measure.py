"""합성 점군의 알려진 원본 행과 기하학적으로 구한 면적·체적을 대조한다."""
from concurrent.futures import CancelledError
from threading import Event

import laspy
import numpy as np
from pyproj import CRS
import pytest

from kpg import cloud_index
from kpg.config import InputError
from kpg.measure import area, distance, volume


ORIGIN = np.array([500000., 4000000., 0.])
SQUARE = np.array([(0, 0, 0), (1, 0, 1), (1, 1, 2), (0, 1, 3)]) + ORIGIN


def make_index(tmp_path, rows, *, crs=True, ext="las"):
    cloud = laspy.create(point_format=7, file_version="1.4")
    cloud.header.scales = np.full(3, 0.001)
    cloud.header.offsets = ORIGIN.copy()
    if crs:
        cloud.header.add_crs(CRS.from_epsg(32652))
    xyz = np.array(rows)[:, :3] + ORIGIN
    cloud.x, cloud.y, cloud.z = xyz.T
    cloud.classification = np.array([row[3] for row in rows], dtype=np.uint8)
    path = tmp_path / f"측정할 원본.{ext}"
    cloud.write(path)
    return cloud_index.open_index(path, cache_dir=tmp_path / "색인")


def test_distance_fields_and_direction():
    vertices = ORIGIN + np.array([(0., 0., 20.), (3., 4., 8.)])
    result = distance(vertices)
    assert (result.horizontal, result.slope_length, result.dz, result.grade) == (5, 13, -12, -240)
    assert result.azimuth == pytest.approx(36.869897646)
    reverse = distance(vertices[::-1])
    assert reverse.azimuth == pytest.approx(216.869897646)
    assert reverse.grade == 240
    assert distance([(0, 0, 0), (-1, 0, 0)]).azimuth == 270
    assert distance([(0, 0, 0), (0, 1, 0)]).azimuth == 0
    vertical = distance([(2, 1, 3), (2, 1, -1)])
    assert (vertical.horizontal, vertical.slope_length, vertical.dz) == (0, 4, -4)
    assert vertical.grade is None and vertical.azimuth is None


@pytest.mark.parametrize("bad", [
    [], [(0, 0, 0)], [(0, 0, 0)] * 2, [(0, 1), (2, 3)], [(0, 1, 2), (3, 4, np.nan)],
    [(0, 1, 2), (3, np.inf, 4)], [(False, 0, 1), (2, 3, 4)], SQUARE,
])
def test_bad_distance(bad):
    with pytest.raises(InputError):
        distance(bad)


def test_area_uses_local_xy_ignores_height_and_winding():
    vertices = np.array([(0, 0, 4), (0.004, 0, 50), (0.004, 0.003, 1), (0, 0.003, -2)]) + ORIGIN
    result = area(vertices)
    assert result.area == pytest.approx(0.000012, abs=1e-11)
    assert result.perimeter == pytest.approx(0.014, abs=1e-9)
    assert area(np.vstack((vertices, vertices[0]))[::-1]) == result


@pytest.mark.parametrize("bad", [
    SQUARE[:2], SQUARE[[0, 2, 3, 1]], SQUARE[[0, 1, 1, 2, 3]], [(0, 0, 0), (1, 1, 1), (2, 2, 3)],
])
def test_invalid_polygon(bad):
    with pytest.raises(InputError):
        area(bad)


def test_weighted_mean_partial_coverage_and_ground_filter(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud_index, "OVERVIEW", 1)
    monkeypatch.setattr(cloud_index, "PAGE", 2)
    index = make_index(tmp_path, [(.1, .1, 8, 2), (.2, .3, 14, 6), (1.1, .2, 6, 2),
                                  (.1, 1.2, 11, 2), (1.3, 1.4, 1000, 2)], ext="laz")
    assert len(index.overview) == 1 and len(index.sizes) > 1
    polygon = ORIGIN + [(0, 0, 0), (1.25, 0, 0), (1.25, 1.5, 0), (0, 1.5, 0)]
    result = volume(index, polygon, base_z=10, step=1)
    # 서남 칸 평균은 11, 동남 칸은 0.25 m², 서북 칸은 0.5 m², 동북 칸은 비어 있다.
    assert (result.area, result.perimeter, result.covered_area) == (1.875, 5.5, 1.75)
    assert result.coverage == pytest.approx(1.75 / 1.875)
    assert (result.points, result.cut, result.fill, result.net) == (4, 1.5, 1, .5)
    ground = volume(index, polygon, base_z=10, step=1, ground=True)
    assert (ground.points, ground.cut, ground.fill, ground.net) == (3, .5, 3, -2.5)


def test_diagonal_weights_and_exterior_points(tmp_path):
    index = make_index(tmp_path, [(.25, .25, 9, 2), (1.5, .5, 14, 2), (.5, 1.5, 12, 2),
                                  (1.7, .8, 1000, 2)])
    triangle = ORIGIN + [(0, 0, 0), (2, 0, 0), (0, 2, 0)]
    result = volume(index, triangle, base_z=10, step=1)
    assert result.points == 3 and result.coverage == 1
    assert (result.area, result.cut, result.fill) == (2, 3, 1)
    assert volume(index, triangle[::-1], base_z=10, step=1) == result


def test_concave_grid_edges_do_not_drop_or_duplicate_points(tmp_path):
    index = make_index(tmp_path, [(0, 0, 12, 2), (2, 1, 13, 2), (1, 2, 14, 2),
                                  (1, 1, 14, 2), (1.5, 1.5, 1000, 2)])
    polygon = ORIGIN + [(0, 0, 0), (2, 0, 0), (2, 1, 0), (1, 1, 0), (1, 2, 0), (0, 2, 0)]
    result = volume(index, polygon, base_z=10, step=1)
    assert (result.area, result.perimeter, result.coverage, result.points) == (3, 8, 1, 4)
    assert (result.cut, result.fill) == (9, 0)


def test_decimal_grid_and_upper_bound(tmp_path):
    index = make_index(tmp_path, [(0, 0, 8, 2), (.1, .1, 12, 2), (.2, .1, 18, 2), (.3, .1, 18, 2)])
    polygon = ORIGIN + [(0, 0, 0), (.3, 0, 0), (.3, .1, 0), (0, .1, 0)]
    result = volume(index, polygon, base_z=10, step=.1)
    assert result.coverage == pytest.approx(1) and result.points == 4
    assert result.cut == pytest.approx(.1) and result.fill == pytest.approx(.02)


def test_decimal_diagonal_includes_each_boundary_point(tmp_path):
    # 0.1 m 격자 대각선의 점도 로컬 x+y가 20 m를 미세하게 넘을 수 있다.
    rows = [(490.013 + i / 10, 490.037 + j / 10, 9 if i + j <= 200 else 999, 2)
            for i in range(201) for j in range(201)]
    rows.append((500.013, 500.038, 999, 2))  # 대각선에서 북쪽으로 1 mm
    index = make_index(tmp_path, rows)
    polygon = ORIGIN + [(490.013, 490.037, 0), (510.013, 490.037, 0), (490.013, 510.037, 0)]
    result = volume(index, polygon, base_z=10)
    assert result.points == 201 * 202 // 2
    assert (result.covered_area, result.fill, result.cut) == (200, 200, 0)


def test_decimal_concave_corner_assigned_to_inside_cell(tmp_path):
    # 오목한 모서리 북동쪽 칸에는 좌표의 반올림 오차로 생긴 얇은 조각만 있다.
    index = make_index(tmp_path, [(.1, .1, 12, 2)])
    polygon = ORIGIN + [(0, 0, 0), (.2, 0, 0), (.2, .1, 0), (.1, .1, 0), (.1, .2, 0), (0, .2, 0)]
    result = volume(index, polygon, base_z=10, step=.1)
    assert result.points == 1
    assert result.coverage == pytest.approx(1 / 3)
    assert result.cut == pytest.approx(.02)


def test_no_ground_and_unknown_crs(tmp_path):
    index = make_index(tmp_path, [(.5, .5, 10, 6)])
    with pytest.raises(InputError, match="사용할 점"):
        volume(index, SQUARE, base_z=10, ground=True)
    undetermined = make_index(tmp_path, [(.5, .5, 10, 6)], crs=False, ext="laz")
    with pytest.raises(InputError, match="좌표계"):
        volume(undetermined, SQUARE, base_z=10)


def test_bad_options_and_changed_source(tmp_path):
    index = make_index(tmp_path, [(.5, .5, 10, 2), (.6, .6, 11, 2)])
    for options in ({"base_z": np.nan}, {"base_z": False}, {"step": np.inf}, {"step": 0},
                    {"step": -1}, {"step": 0.0001}, {"step": 1e-300}, {"ground": 1}):
        with pytest.raises(InputError):
            volume(index, SQUARE, **{"base_z": 10, **options})
    with pytest.raises(InputError, match="체적"):
        volume(index, SQUARE, base_z=1e308)
    with index.path.open("ab") as stream:
        stream.write(b"x")
    with pytest.raises(InputError, match="변경"):
        volume(index, SQUARE, base_z=10)


def test_cancel_before_and_during_read(tmp_path, monkeypatch):
    index = make_index(tmp_path, [(.5, .5, 10, 2)])
    cancel = Event()
    cancel.set()
    with pytest.raises(CancelledError):
        volume(index, SQUARE, base_z=10, cancel=cancel)
    cancel.clear()
    read = index.read

    def stop(i):
        cancel.set()
        return read(i)

    monkeypatch.setattr(index, "read", stop)
    with pytest.raises(CancelledError):
        volume(index, SQUARE, base_z=10, cancel=cancel)
