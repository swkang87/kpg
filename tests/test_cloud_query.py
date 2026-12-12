"""실제 파일이나 Qt 없이 원본 행, 투영, 검색, 페이지 읽기 한도를 확인한다."""
from concurrent.futures import CancelledError
from threading import Event
import tracemalloc

import numpy as np
import pytest

from kpg.cloud_index import Batch
from kpg.cloud_query import Camera, Hit, nearest, pick, projected_bounds, visible
from kpg.config import InputError


class FakeIndex:
    def __init__(self, xyz, pages, *, color=True):
        self.xyz = np.asarray(xyz, np.float64)
        self.count = len(self.xyz)
        self.pages = [np.asarray(rows, np.uint64) for rows in pages]
        self.sizes = np.array([len(rows) for rows in pages])
        self.bounds = np.array([(self.xyz[rows].min(axis=0), self.xyz[rows].max(axis=0)) for rows in pages])
        self.rgb = np.arange(3 * self.count, dtype=np.uint8).reshape(-1, 3) if color else None
        self.classes = np.arange(self.count, dtype=np.uint8) % 7
        self.reads = []

    def read(self, i, limit=None):
        self.reads.append((i, limit))
        rows = self.pages[i][:limit]
        return Batch(self.xyz[rows], self.rgb[rows] if self.rgb is not None else None, rows, self.classes[rows])


def camera(**kwargs):
    fields = dict(origin=np.zeros(3), axes=np.eye(3), center=(0, 0), scale=1, width=100, height=60)
    return Camera(**{**fields, **kwargs})


def check_rows(index, points):
    assert len(np.unique(points.ids)) == len(points)
    assert points.xyz.dtype == np.float64 and points.ids.dtype == np.uint64
    np.testing.assert_array_equal(points.xyz, index.xyz[points.ids])
    np.testing.assert_array_equal(points.classification, index.classes[points.ids])
    if index.rgb is None:
        assert points.rgb is None
    else:
        np.testing.assert_array_equal(points.rgb, index.rgb[points.ids])


def test_millimetres_at_large_coordinates_and_edges():
    origin = np.array([500_000., 4_000_000., 100.])
    offsets = np.array([[-1, -1, 1], [2.5, 1, 2], [3, 1, 3], [0, 2, 4], [-1.25, 0, 5], [0, 0, 6]])
    xyz = origin + offsets / 1024
    index = FakeIndex(xyz, [[0, 1], [2, 3, 5], [4]])
    cam = camera(origin=origin, center=(1, 1), scale=1024, width=4, height=3)
    screen = cam.project(xyz)
    np.testing.assert_array_equal(screen[:, :2], offsets[:, :2] + 1)
    np.testing.assert_array_equal(screen[:, 2], offsets[:, 2] / 1024)
    result = visible(index, cam, 10)
    assert (result.pages, result.candidates, result.scanned) == (2, 5, 5)
    assert index.reads == [(0, None), (1, None)]
    np.testing.assert_array_equal(result.points.ids, [0, 1, 5])
    check_rows(index, result.points)
    assert pick(index, cam, 1, 1, radius=0).id == 5
    assert nearest(index, *xyz[0, :2], radius=0).id == 0


def test_rotated_view_and_click_match_brute_force():
    rng = np.random.default_rng(732)
    origin = np.array([320_000.25, 4_082_001.07, 12.73])
    pages = np.arange(800).reshape(40, 20)
    xyz = origin + np.repeat(rng.normal(0, 5, (40, 3)), 20, axis=0) + rng.normal(size=(800, 3))
    index = FakeIndex(xyz, pages)
    for _ in range(6):
        axes, _ = np.linalg.qr(rng.normal(size=(3, 3)))
        cam = camera(origin=origin, axes=axes, scale=14.5, center=(51.3, 28.7))
        # 각 페이지의 여덟 모서리를 모두 투영한 범위와 비교한다.
        corners = np.where(np.indices((2, 2, 2)).reshape(3, -1).T,
                           index.bounds[:, :1], index.bounds[:, 1:]).reshape(-1, 3)
        bounds = (corners - origin) @ axes[:2].T
        low, high = projected_bounds(index, origin, axes)
        np.testing.assert_allclose(low, bounds.min(axis=0))
        np.testing.assert_allclose(high, bounds.max(axis=0))
        screen = (xyz - origin) @ axes.T
        screen[:, :2] = screen[:, :2] * cam.scale + cam.center
        x, y, depth = screen.T
        rows = np.flatnonzero((0 <= x) & (x < cam.width) & (0 <= y) & (y < cam.height))
        result = visible(index, cam, index.count)
        assert 0 < result.pages < len(pages)
        np.testing.assert_array_equal(np.sort(result.points.ids), rows)
        check_rows(index, result.points)
        for cx, cy in screen[rows[:3], :2] + 1:
            distances = np.hypot(x - cx, y - cy)
            winner = np.lexsort((np.arange(len(x)), -depth, distances))[0]
            hit = pick(index, cam, cx, cy)
            assert hit.id == winner and hit.distance == pytest.approx(distances[winner])
            assert hit.xyz == tuple(xyz[winner]) and hit.classification == index.classes[winner]


def test_display_quotas_are_proportional_and_exact_queries_ignore_them():
    xyz = np.column_stack([np.arange(100), np.zeros((100, 2))])
    index = FakeIndex(xyz, [range(7), range(7, 42), range(42, 100)], color=False)
    result = visible(index, camera(), 20)
    assert index.reads == [(0, 1), (1, 7), (2, 12)]
    assert result.scanned == len(result.points) == 20 and 97 not in result.points.ids
    check_rows(index, result.points)
    index.reads.clear()
    assert pick(index, camera(), 97, 0, 0) == nearest(index, 97, 0, 0) == Hit((97, 0, 0), 97, 6, 0)
    assert index.reads == [(2, None), (2, None)]


def test_radius_is_circular_and_ties_use_depth_then_id():
    xyz = [[3, 4, 1], [0, 5, 8], [-3, -4, 8], [3, 4, 1], [0, -5, 1], [4, 4, 9]]
    index = FakeIndex(xyz, [[2, 4], [3, 1, 0], [5]])
    cam = camera(axes=np.diag([1, 1, -1]), scale=2, center=(30, 30))
    assert nearest(index, 0, 0, 5) == Hit((0, 5, 8), 1, 1, 5)
    assert pick(index, cam, 30, 30, 10) == Hit((3, 4, 1), 0, 0, 10)
    assert nearest(index, 0, 0, 4.99) is None
    assert pick(index, cam, 30, 30, 9.99) is None
    assert all(page != 2 for page, _ in index.reads)


@pytest.mark.parametrize("budget", [1, 2, 3, 5, 6, 8, 10, 11])
def test_extend_prefix_without_duplicate_points(budget):
    xyz = [[x, 1, 1] for x in [-1, 3, 4, -1, -1, 6, 7, 8, 9, 10]]
    index = FakeIndex(xyz, [[0, 1, 2], [3, 4, 5, 6, 7, 8, 9]])
    result = visible(index, camera(), budget)
    assert sum(limit or index.sizes[page] for page, limit in index.reads) <= 4 * budget
    assert result.scanned <= min(3 * budget, len(xyz))
    assert len(result.points) == min(budget, 7)
    assert (result.points.xyz[:, 0] >= 0).all()
    check_rows(index, result.points)


def test_no_overlapping_page_is_not_read():
    index = FakeIndex([[-1000, -1000, 0]], [[0]])
    result = visible(index, camera(), 10)
    assert result.candidates == result.pages == result.scanned == len(result.points) == 0
    assert result.points.xyz.shape == result.points.rgb.shape == (0, 3)
    assert nearest(index, 0, 0, 1) is None and pick(index, camera(), 0, 0) is None
    assert not index.reads


def test_large_index_only_allocates_display_samples():
    class LargeIndex:
        sizes = np.full(3072, 32_768)
        count = int(sizes.sum())
        bounds = np.tile([[-10., 0, 0], [10., 1, 2]], (len(sizes), 1, 1))
        requested = 0

        def read(self, i, limit=None):
            assert limit is not None and 0 < limit < 100
            self.requested += limit
            xyz = np.zeros((limit, 3))
            xyz[:, 0] = np.where(np.arange(limit) % 2 == 0, -10, 10)
            ids = np.arange(limit, dtype=np.uint64) + i * 32_768
            return Batch(xyz, np.zeros((limit, 3), np.uint8), ids, np.zeros(limit, np.uint8))

    index, budget = LargeIndex(), 32_000
    tracing = tracemalloc.is_tracing()
    if not tracing:
        tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        baseline = tracemalloc.get_traced_memory()[0]
        result = visible(index, camera(), budget)
        peak = tracemalloc.get_traced_memory()[1] - baseline
    finally:
        if not tracing:
            tracemalloc.stop()
    assert result.candidates == index.count > 100_000_000
    assert len(np.unique(result.points.ids)) == len(result.points) == budget
    assert index.requested <= 4 * budget
    assert peak < 8 * budget * (24 + 3 + 8 + 1)


@pytest.mark.parametrize("query", [
    lambda i, c: visible(i, camera(), 10, c),
    lambda i, c: pick(i, camera(), 0, 0, cancel=c),
    lambda i, c: nearest(i, 0, 0, 1, c),
])
def test_cancellation_before_and_during_read(query, monkeypatch):
    index = FakeIndex([[0, 0, 0], [0, 0, 1]], [[0], [1]])
    event = Event()
    event.set()
    with pytest.raises(CancelledError):
        query(index, event)
    assert not index.reads
    event.clear()
    read = index.read

    def stop(i, limit=None):
        event.set()
        return read(i, limit)

    monkeypatch.setattr(index, "read", stop)
    with pytest.raises(CancelledError):
        query(index, event)
    assert index.reads == [(0, None)]


@pytest.mark.parametrize("bad", [
    {"origin": [0, 0, np.nan]}, {"origin": [0, 0, 10**500]}, {"axes": np.eye(2)}, {"axes": np.full((3, 3), np.inf)},
    {"scale": 0}, {"scale": np.inf}, {"center": (0, np.nan)}, {"width": True}, {"height": 0},
])
def test_invalid_camera(bad):
    with pytest.raises(InputError):
        camera(**bad)


def test_invalid_query_and_nonfinite_source():
    index = FakeIndex([[0, 0, 0]], [[0]])
    for bad in (-1, True, np.inf, np.nan):
        with pytest.raises(InputError):
            visible(index, camera(), bad)
        with pytest.raises(InputError):
            nearest(index, 0, 0, bad)
        with pytest.raises(InputError):
            pick(index, camera(), 0, 0, bad)
    with pytest.raises(InputError):
        nearest(index, np.nan, 0, 1)
    with pytest.raises(InputError):
        pick(index, camera(), 0, np.inf)
    assert not index.reads
    index.xyz[0, 1] = np.nan
    with pytest.raises(InputError):
        nearest(index, 0, 0, 1)
    with pytest.raises(InputError):
        visible(index, camera(), 10)
    index.bounds[0, 1, 1] = np.inf
    with pytest.raises(InputError):
        pick(index, camera(), 0, 0)
