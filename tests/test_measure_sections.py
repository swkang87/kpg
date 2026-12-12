"""합성 원본점으로 직선 종횡단의 위치·통계·빈 구간을 검사한다."""
from concurrent.futures import CancelledError
from threading import Event

import laspy
import numpy as np
from pyproj import CRS
import pytest

from kpg import cloud_index, measure_sections
from kpg.config import InputError
from kpg.measure_sections import profiles
from kpg.sections import Section, build_profile


NORTH = [(0, 0, 10), (0, 10, 20)]


class Index:
    crs = "EPSG:5187"

    def __init__(self, xyz, classes=None, chunk=3):
        xyz = np.asarray(xyz, dtype=float)
        classes = np.full(len(xyz), 2, np.uint8) if classes is None else np.asarray(classes, np.uint8)
        self.pages = []
        for i in range(0, len(xyz), chunk):
            rows = np.arange(i, min(i + chunk, len(xyz)), dtype=np.uint64)
            self.pages.append(cloud_index.Batch(xyz[rows], None, rows, classes[rows]))
        self.bounds = np.array([[p.xyz.min(axis=0), p.xyz.max(axis=0)] for p in self.pages])
        self.reads = []

    def check_source(self):
        pass

    def read(self, i, limit=None):
        assert limit is None
        self.reads.append(i)
        return self.pages[i]


def test_longitudinal_uses_full_band_but_stops_at_endpoints():
    index = Index([[-0.25, 0, 99], [0, 0, 2], [1, .5, 8], [1, .5001, 1000], [2, 0, 5],
                   [6.25, 0, 7], [10, 0, 11], [10.25, 0, 200]])
    line, *cuts = profiles(index, [(0, 0, -30), (10, 0, 50)], step=2, band=1, spacing=4, width=2)
    assert line.station is None and [c.station for c in cuts] == [0, 4, 8, 10]
    np.testing.assert_array_equal(line.counts, [2, 1, 0, 1, 1])
    np.testing.assert_allclose(line.heights, [5, 5, np.nan, 7, 11])
    np.testing.assert_allclose(line.offsets, [.5, 2, 5, 6.25, 10])
    assert np.isnan(cuts[1].heights).all() and not cuts[1].counts.any()
    assert cuts[0].counts.sum() == cuts[-1].counts.sum() == 2
    assert index.reads == [0, 1, 2]


def test_cross_boundaries_left_negative_right_positive():
    points = [[-2, 4.5, 1], [-1.5, 5, 3], [-1, 5, 4], [0, 5, 10], [1, 5.5, 6],
              [2, 5.5, 8], [-2.01, 5, 100], [2, 5.5001, 100]]
    section = profiles(Index(points), NORTH, step=1, width=2, band=1)[2]
    assert section.station == 5
    np.testing.assert_array_equal(section.counts, [2, 1, 1, 2])
    np.testing.assert_allclose(section.offsets, [-1.75, -1, 0, 1.5])
    np.testing.assert_allclose(section.heights, [2, 4, 10, 7])
    reverse = profiles(Index([[-1.5, 5, 3], [1.5, 5, 8]]), NORTH[::-1], step=1, width=2)[2]
    np.testing.assert_allclose(reverse.heights, [8, np.nan, np.nan, 3])
    np.testing.assert_allclose(reverse.offsets, [-1.5, -.5, .5, 1.5])


def test_median_of_all_points_matches_existing_section_statistic():
    offsets = np.array([-1.85, -1.4, -1.16, -1.25, -.96, .1, .91, 1.3, 1.8])
    heights = np.array([1., 2., 3., 80., 7., 11., -5., 19., 4.])
    section = Section("시험", 5, (0, 5), (0, 1), 2, 2, [offsets], [heights])
    expected, _, _ = build_profile(section, 1, "median", 1)
    index = Index(np.column_stack([offsets, np.full(len(offsets), 5), heights]), chunk=3)
    profile = profiles(index, NORTH, step=1, width=2)[2]
    np.testing.assert_allclose(np.column_stack([profile.offsets, profile.heights, profile.counts]), expected)
    assert profile.heights[0] == 2.5


def test_overlapping_last_two_strips_and_partial_bins():
    index = Index([[0, 1.1, 9]])
    line, start, one, end = profiles(index, [(0, 0, -3), (0, 1.2, 3)], spacing=1, width=.8)
    assert [start.station, one.station, end.station] == [0, 1, 1.2]
    np.testing.assert_allclose(line.offsets, [.25, .75, 1.1])
    np.testing.assert_allclose(start.offsets, [-.55, -.05, .45, .75])
    assert not start.counts.any()
    for cut in (one, end):
        np.testing.assert_array_equal(cut.counts, [0, 1, 0, 0])
        np.testing.assert_allclose(cut.heights, [np.nan, 9, np.nan, np.nan])
    # 0.1 m의 세 배에 실수 오차가 있어도 끝 측점을 중복해서 만들지 않는다.
    small = profiles(Index([[0, .3, 0]]), [(0, 0, 0), (0, .1 * 3, 0)], spacing=.1, step=.1)
    assert len(small) == 5 and len(small[0].heights) == 3


def test_real_las_oblique_millimetre_points_and_ground_filter(tmp_path, monkeypatch):
    origin = np.array([500_000.013, 4_000_000.037])
    tangent = np.array([.6, .8])
    right = np.array([.8, -.6])
    vertices = np.array([[*origin, 30], [*(origin + tangent * 10), 45]])
    along = np.array([0, 5, 5, 5, 5.25, 10])
    offsets = np.array([0, -2, 0, 0, 2, 0])
    xy = origin + np.outer(along, tangent) + np.outer(offsets, right)
    las = laspy.create(point_format=6, file_version="1.4")
    las.header.scales = np.full(3, .001)
    las.header.offsets = np.r_[origin, 0.]
    las.header.add_crs(CRS.from_epsg(32652))
    las.x, las.y = xy.T
    las.z = np.array([30., 32., 34.001, 50., 37., 45.])
    las.classification = np.array([2, 2, 2, 6, 2, 2], np.uint8)
    path = tmp_path / "대각선 합성 점군.las"
    las.write(path)
    monkeypatch.setattr(cloud_index, "OVERVIEW", 1)
    monkeypatch.setattr(cloud_index, "PAGE", 2)
    index = cloud_index.open_index(path, cache_dir=tmp_path / "색인")
    assert len(index.overview) == 1
    all_points = profiles(index, vertices, width=2, step=1)
    line, first, middle, last = profiles(index, vertices, width=2, step=1, ground=True)
    assert first.station == 0 and middle.station == 5 and last.station == pytest.approx(10)
    np.testing.assert_array_equal(middle.counts, [1, 0, 1, 1])
    np.testing.assert_allclose(middle.heights, [32, np.nan, 34.001, 37], rtol=0, atol=1e-8)
    assert all_points[2].heights[2] == pytest.approx(42.0005)
    assert line.counts.sum() == 3 and len(line.heights) == 10
    np.testing.assert_allclose(line.heights[[0, 5, 9]], [30., 34.001, 45.])


def test_empty_longitudinal_is_allowed_only_if_a_cross_section_has_data():
    index = Index([[3, 5, 100]], classes=[6])
    line, _, middle, _ = profiles(index, NORTH)
    assert np.isnan(line.heights).all() and middle.counts.sum() == 1
    with pytest.raises(InputError, match="점이 없습니다"):
        profiles(index, NORTH, ground=True)
    with pytest.raises(InputError, match="점이 없습니다"):
        profiles(Index([[3, 2, 0]]), NORTH)
    outside = Index([[1000, 2000, 0]])
    with pytest.raises(InputError, match="점이 없습니다"):
        profiles(outside, NORTH)
    assert not outside.reads


@pytest.mark.parametrize("vertices", [
    [], [(0, 0, 1)], [(0, 0), (1, 1)], [(0, 0, 1), (0, 0, 2)], [*NORTH, (0, 11, 5)],
    [(0, 0, 1), (1, 1, np.nan)], [(np.inf, 0, 0), (1, 1, 1)], [(True, 0, 1), (0, 1, 1)],
])
def test_two_distinct_finite_positions_required(vertices):
    with pytest.raises(InputError):
        profiles(Index([[0, 0, 1]]), vertices)


@pytest.mark.parametrize("bad", [
    {"step": 0}, {"step": 1000.001}, {"step": np.nan}, {"band": True}, {"band": .009},
    {"spacing": -1}, {"spacing": 10_001}, {"width": "5"}, {"width": np.inf}, {"ground": 1},
])
def test_invalid_settings_before_reading(bad):
    index = Index([[0, 0, 1]])
    with pytest.raises(InputError):
        profiles(index, NORTH, **bad)
    assert not index.reads


def test_limits_before_allocating_intervals_or_repeated_points(monkeypatch):
    index = Index([[0, 0, 1]])
    with pytest.raises(InputError, match="10,000"):
        profiles(index, [(0, 0, 0), (100, 0, 0)], spacing=.01)
    with pytest.raises(InputError, match="500,000"):
        profiles(index, NORTH, step=.01, width=10_000)
    assert not index.reads
    monkeypatch.setattr(measure_sections, "MAX_POINTS", 3)
    # 종단 1회 + 폭이 겹친 세 횡단에 각 1회 반영되므로 총 네 번이다.
    with pytest.raises(InputError, match="범위"):
        profiles(index, NORTH, band=20)
    assert sum(c.counts.sum() for c in profiles(index, NORTH, band=10)) == 3


def test_index_checks_and_cancellation(monkeypatch):
    index = Index([[0, 0, 1], [0, 1, 2]], chunk=1)
    index.crs = "미지정"
    with pytest.raises(InputError, match="좌표계"):
        profiles(index, NORTH)
    index.crs = "EPSG:5187"
    cancel = Event()
    cancel.set()
    with pytest.raises(CancelledError):
        profiles(index, NORTH, cancel=cancel)
    assert not index.reads
    cancel.clear()
    read = index.read

    def stop(i):
        cancel.set()
        return read(i)

    monkeypatch.setattr(index, "read", stop)
    with pytest.raises(CancelledError):
        profiles(index, NORTH, cancel=cancel)
    assert index.reads == [0]
