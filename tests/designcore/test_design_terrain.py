"""합성 TIN의 측선 절단을 해석해와 독립 삼각형 보간으로 검산한다."""
from dataclasses import replace
from math import cos, inf, nan, sin

import numpy as np
import pytest

pytest.importorskip("scipy")
from designcore.alignment import Position, build_alignment
from designcore.geometry import profile
from designcore.model import Point, Section
from kpg.design_terrain import Terrain
from kpg.tin_mesh import triangulate


NORTH = Position(0, 0, 0, 0, 1, 1, 0)


def mesh(xyz, constraints=(), max_edge=100):
    return triangulate(np.array(xyz, dtype=float), constraints, max_edge, 90)


def check_points(points, expected, tol=1e-11):
    assert isinstance(points, tuple)
    assert [p.offset_m for p in points] == pytest.approx([a for a, _ in expected], abs=tol)
    assert [p.elevation_m for p in points] == pytest.approx([b for _, b in expected], abs=tol)
    assert all(type(p.offset_m) is float and type(p.elevation_m) is float for p in points)
    assert [p.point_seq for p in points] == list(range(1, len(points)+1))
    assert all(p.source_id == "__tin__" and p.source_row == 0 for p in points)


def test_partial_triangle_with_no_edge_crossings_in_requested_range():
    # 삼각형 면 안의 양 끝, 원점 모두 z=8+2E+N 위에 있어야 한다.
    t = Terrain(mesh([(-5, -3, -5), (5, -3, 15), (0, 7, 15)]))
    check_points(t.section(NORTH, 1, 2), [(-1, 6), (0, 8), (2, 12)])
    east = build_alignment([dict(e_m=0, n_m=0), dict(e_m=1, n_m=0)]).at(0)
    check_points(t.section(east, 2, 1), [(-2, 10), (0, 8), (1, 7)])


def test_constraints_preserved_and_integrated_without_resampling():
    # 지정한 대각선에서 방향이 꺾인다. 반대 대각선이면 다른 면적이 나온다.
    xyz = [(-3, -2, 0), (3, -2, 0), (3, 2, 4), (-3, 2, 0)]
    q = replace(NORTH, e_m=-1)
    ground = Terrain(mesh(xyz, [[0, 2]])).section(q, 2, 4)
    check_points(ground, [(-2, 0), (0, 4/3), (1, 2), (4, 2)])
    section = Section("C", "S", 0, "single", "시점", ground, (Point(-2, 1), Point(4, 1)))
    quantities, error = profile(section)
    assert not error
    assert (quantities.cut, quantities.fill) == pytest.approx((3.75, .75))
    other = Terrain(mesh(xyz, [[1, 3]])).section(q, 2, 4)
    check_points(other, [(-2, 0), (0, 0), (1, 0), (4, 2)])


def test_line_along_shared_edges_vertices_and_outer_boundary():
    xyz = [(x, y, 10+x*y) for x in (-3, 0, 1, 3) for y in (-2, 0, 2)]
    t = Terrain(mesh(xyz))
    # 같은 변을 공유하는 두 면과 꼭짓점 하나만 닿는 면이 섞인 경우다.
    check_points(t.section(NORTH, 3, 3), [(-3, 10), (0, 10), (1, 10), (3, 10)])
    q = replace(NORTH, n_m=2)
    check_points(t.section(q, 3, 3), [(-3, 4), (0, 10), (1, 12), (3, 16)])
    assert t.section(replace(q, n_m=2.0000001), 3, 3) == ()
    assert t.section(q, 3.0000001, 3) == ()
    assert t.section(q, 3, 3.0000001) == ()


def test_corner_contact_or_no_intersection_is_not_coverage():
    t = Terrain(mesh([(0, 0, 9), (-2, 3, 0), (2, 3, 12)]))
    assert t.section(NORTH, 1, 1) == ()
    assert t.section(replace(NORTH, n_m=3.1), 1, 1) == ()


def test_hole_from_edge_limit_cannot_be_bridged_even_with_both_ends_valid():
    xyz = [(x, y, x) for x in (-3, -2, 2, 3) for y in (-1, 1)]
    t = Terrain(mesh(xyz, max_edge=3))
    assert t.section(NORTH, 2.75, 2.75) == ()
    assert t.section(replace(NORTH, e_m=-2.5), .5, .5)
    assert t.section(replace(NORTH, e_m=2.5), .5, .5)


def test_very_narrow_side_gap_is_not_masked_by_valid_center():
    m = mesh([(x, y, 0) for x in (-3, 0, .45, .4500001, 2) for y in (-1, 1)])
    x = m.xyz[m.triangles, 0]
    m.accepted[(x.min(axis=1) == .45) & (x.max(axis=1) == .4500001)] = False
    t = Terrain(m)
    assert t.section(NORTH, 1, 1) == ()
    assert t.section(NORTH, 1, .45)
    assert t.section(NORTH, 1, .4500001) == ()


def test_large_coordinates_oblique_shared_edge_and_narrow_steep_feature():
    e, n = 11_000_000., 30_000_000.
    u, v = cos(.73), sin(.73)
    q = Position(2, e, n, -v, u, u, v)
    expected = [(-4, 0), (0, 2), (.123456, 0), (.123460, 4), (2, 1)]
    xyz = [(e+x*u-y*v, n+x*v+y*u, z) for x, z in expected for y in (-2, 0, 2)]
    # 회전 반올림이 볼록 껍질에 납작한 외곽 삼각형을 만들지 않게 모서리를 따로 둔다.
    xyz.extend((e+x, n+y, 0) for x in (-10, 10) for y in (-10, 10))
    t = Terrain(mesh(xyz))
    points = t.section(q, 4, 2)
    check_points(points, expected, 2e-8)
    assert (points[0].offset_m, points[1].offset_m, points[-1].offset_m) == (-4, 0, 2)
    assert not t.section(q, 20, 2)


@pytest.mark.parametrize("bad", [0, -.1, nan, inf, True, None, "1"])
def test_bad_width(bad):
    t = Terrain(mesh([(-1, 0, 0), (1, 0, 0), (0, 1, 0)]))
    with pytest.raises(ValueError, match="폭"):
        t.section(NORTH, bad, 1)
    with pytest.raises(ValueError, match="폭"):
        t.section(NORTH, 1, bad)


@pytest.mark.parametrize("bad", [dict(e_m=nan), dict(n_m=inf), dict(right_e=2), dict(right_n=nan)])
def test_bad_position(bad):
    t = Terrain(mesh([(-1, 0, 0), (1, 0, 0), (0, 1, 0)]))
    with pytest.raises(ValueError, match="좌표"):
        t.section(replace(NORTH, **bad), 1, 1)


def test_diagonal_on_irregular_terrain_against_independent_interpolation():
    from scipy.interpolate import LinearNDInterpolator

    rng = np.random.default_rng(3401)
    xy = np.vstack([rng.uniform(-8, 8, (640, 2)), [[-9, -9], [-9, 9], [9, -9], [9, 9]]])
    z = rng.normal(15, 3, len(xy))
    independent = LinearNDInterpolator(xy, z)
    terrain = Terrain(mesh(np.column_stack([xy, z])))
    route = build_alignment([dict(e_m=-4, n_m=0), dict(e_m=0, n_m=0, radius_m=3),
                             dict(e_m=0, n_m=4)])
    for m in (0, 1.25, 2.75, 3.25, 4.8, 6.25):
        q = route.at(m)
        points = terrain.section(q, 2.4, 3.75)
        d = np.array([p.offset_m for p in points])
        h = np.array([p.elevation_m for p in points])
        assert d[0] == -2.4 and d[-1] == 3.75 and (d == 0).sum() == 1
        assert (np.diff(d) > 0).all()
        # 모든 꺾임점과 그 사이 구간 전체를 별도의 보간기로 검산한다.
        samples = np.concatenate([d, (d[:-1]+d[1:])/2, np.linspace(-2.4, 3.75, 217)])
        expected = independent(q.e_m + q.right_e*samples, q.n_m + q.right_n*samples)
        assert np.interp(samples, d, h) == pytest.approx(expected, abs=1e-10)


def test_repeat_uses_only_same_mesh_coordinates_width_and_direction(monkeypatch):
    xyz = [(-4, -4, 1), (4, -4, 2), (4, 4, 5), (-4, 4, 3)]
    t = Terrain(mesh(xyz))
    original = t._cut
    calls = []

    def count(*args):
        calls.append(args)
        return original(*args)

    monkeypatch.setattr(t, "_cut", count)
    first = t.section(NORTH, 1, 2)
    assert t.section(replace(NORTH, station_m=90), 1, 2) is first
    assert len(calls) == 1
    for p in (replace(NORTH, n_m=1e-8), replace(NORTH, e_m=.0001),
              replace(NORTH, right_e=-1)):
        assert t.section(p, 1, 2) != first
    assert t.section(NORTH, 1, 2.01) != first
    assert t.section(NORTH, .99, 2) != first
    assert len(calls) == 6
    assert Terrain(mesh([(x, y, z+1) for x, y, z in xyz])).section(NORTH, 1, 2) != first
    with pytest.raises(ValueError, match="폭"):
        t.section(NORTH, True, 2)


def test_cache_limits_count_points_and_missing_profiles():
    t = Terrain(mesh([(-5, -3, -5), (5, -3, 15), (0, 7, 15)]))
    t._max_sections, t._max_points = 2, 3
    first = t.section(NORTH, 1, 2)
    assert len(first) == 3
    assert t.section(NORTH, 1, 2.1)
    assert t._point_count == 3 and len(t._profiles) == 1
    for i in range(3):
        assert not t.section(NORTH, 1, 50+i)
    assert t._point_count == 0 and len(t._profiles) == 2
    t._max_points = 2
    assert t.section(NORTH, 1, 2) == first and t._point_count == 0


def test_empty_accepted_mesh_has_no_cached_fake_heights():
    m = mesh([(0, 0, 0), (1, 0, 1), (0, 1, 1)])
    m.accepted[:] = False
    t = Terrain(m)
    assert t.section(NORTH, 1, 1) == t.section(NORTH, 1, 1) == ()
