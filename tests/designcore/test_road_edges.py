"""합성 구조물과 사면의 끝점, 단차 및 절성토량을 기하 정해로 검산한다."""
import math

import pytest

from designcore.model import Point, Section
from designcore.quantity import calculate
from designcore.road import make_template
from designcore.road_edges import build_edges


def line(*coords):
    return tuple(Point(*pair) for pair in coords)


BASE = line((-1, 0), (0, 0), (1, 0))
SLOPE = dict(cut_hv=1, fill_hv=2, max_width_m=4)
BOTH = build_edges(dict(left=dict(slope=SLOPE), right=dict(slope=SLOPE)))


def areas(ground, design):
    row, = calculate([Section("A", "S", 0, "single", "시험", ground, design)]).rows
    assert not row.issue
    return row.cut_m2, row.fill_m2


def test_clip_without_edges_keeps_interior_breaks_and_source_rows():
    edges = build_edges({})
    observed = (Point(-3, 0, "G", 2, 1), Point(0, 3, "G", 3, 2), Point(3, 6, "G", 4, 3))
    clipped, design = edges.extend(BASE, observed)
    assert edges.bounds(BASE) == (1, 1)
    assert design == BASE
    assert clipped == (Point(-1, 2, point_seq=1), observed[1], Point(1, 4, point_seq=3))
    assert areas(clipped, design) == (6, 0)


def test_rectangular_ditches_are_mirrored_and_relative_to_the_bottom_edge():
    path = [[0, -.4], [1, -.4], [1, 0]]
    edges = build_edges({"left": {"path": path}, "right": {"path": path}})
    path[0][1] = 999
    base = line((-2.5, 4), (-2, 4), (0, 5), (2, 4))
    assert edges.bounds(base) == (3.5, 3)
    ground, design = edges.extend(base, line((-5, 4), (5, 4)))
    assert ground == line((-3.5, 4), (3, 4))
    assert design == line((-3.5, 4), (-3.5, 3.6), (-2.5, 3.6), (-2.5, 4),
                          (-2, 4), (0, 5), (2, 4), (2, 3.6), (3, 3.6), (3, 4))
    assert areas(ground, design) == pytest.approx((.8, 2))


def test_opposite_slopes_with_center_step_and_different_ratios():
    assert BOTH.bounds(BASE) == (5, 5)
    ground, design = BOTH.extend(BASE, line((-5, 1), (0, 1), (0, -1), (5, -1)))
    assert ground == line((-2, 1), (0, 1), (0, -1), (3, -1))
    assert design == (Point(-2, 1), *BASE, Point(3, -1))
    assert areas(ground, design) == (1.5, 2)


def test_slope_origin_is_end_of_path_and_width_limit_is_inclusive():
    side = dict(path=[[0, -.5], [.3, -.5], [.8, -1]], slope=SLOPE | dict(max_width_m=1))
    edges = build_edges(dict(right=side))
    assert edges.bounds(BASE) == (1, 2.8)
    assert edges.bounds(BASE, with_slopes=False) == (1, 1.8)
    ground, design = edges.extend(BASE, line((-2, 0), (3, 0)))
    assert design == (*BASE, Point(1, -.5), Point(1.3, -.5), Point(1.8, -1), Point(2.8, 0))
    assert areas(ground, design) == pytest.approx((.15 + .375 + .5, 0))
    assert edges.extend(BASE, line((-2, .0001), (3, .0001))) == ((), BASE)


def test_first_hit_detached_from_later_crossings_and_vertex_touch():
    # 좌측 -2에서 지반이 사면에 접한 뒤 떨어진다. 우측은 첫 구간에서 1 + 2/3에 교차한다.
    data = line((-5, 1), (-3, 3), (-2, 1), (-1, 2), (1, 2), (2, 0), (3, 3), (5, 0))
    ground, design = BOTH.extend(BASE, data)
    assert design[0] == Point(-2, 1)
    assert design[-1] == Point(5/3, 2/3)
    assert ground == (design[0], *data[3:5], design[-1])
    assert areas(ground, design) == pytest.approx((4 + 1 + 2/3, 0))


def test_vertical_ground_intersections_preserve_only_the_inside_of_both_walls():
    ground, design = BOTH.extend(BASE, line((-5, -1), (-2, -1), (-2, 2), (2, 2), (2, -1), (5, -1)))
    assert ground == line((-2, 1), (-2, 2), (2, 2), (2, 1))
    assert design == (Point(-2, 1), *BASE, Point(2, 1))
    assert areas(ground, design) == (7, 0)
    # 수직벽의 안쪽 꼭짓점을 정확히 맞히면 같은 높이를 중복 기록하지 않는다.
    g, _ = BOTH.extend(BASE, line((-2, -1), (-2, 1), (2, 1), (2, -1)))
    assert g == line((-2, 1), (2, 1))


def test_rounding_intersection_to_wall_offset_does_not_create_a_third_point():
    data = line((-1, 3), (2, 3), (2, math.nextafter(1, 2)), (3, -3))
    ground, design = build_edges(dict(right=dict(slope=SLOPE))).extend(BASE, data)
    assert ground == line((-1, 3), (2, 3), (2, 1))
    assert design == (*BASE, Point(2, 1))
    assert areas(ground, design) == (8.5, 0)
    # 2/3의 십진수와 정확한 교점의 미세한 차이도 같은 점 두 개로 내보내지 않는다.
    data = line((-1, 3), (3, 2/3), (3, 1.5), (6, -2))
    edges = build_edges(dict(right=dict(slope=SLOPE | {"cut_hv": 3})))
    g, d = edges.extend(BASE, data)
    assert g == data[:2] and d[-1] == g[-1]


def test_slope_origin_on_ground_or_wall_has_zero_length():
    assert BOTH.extend(BASE, line((-3, 0), (3, 0))) == (line((-1, 0), (1, 0)), BASE)
    ground, design = BOTH.extend(BASE, line((-3, 1), (-1, 1), (-1, -1), (1, 1), (1, -1), (3, -1)))
    assert design == BASE
    assert ground == line((-1, 0), (-1, -1), (1, 1), (1, 0))
    assert areas(ground, design) == (.5, .5)


def test_removal_changes_cut_to_fill_and_intersects_vertical_removal_wall():
    side = dict(width_m=1, slope_pct=0)
    t = make_template(dict(left=side, right=side, pavement_m=0,
                           removal=dict(left_m=2, right_m=1.5, depth_m=1)))
    base, raw = t.design(0), line((-5, .5), (5, .5))
    assert BOTH.extend(base, raw)[1] == (Point(-1.5, .5), *BASE, Point(1.5, .5))
    ground, design = BOTH.extend(base, t.strip(raw))
    assert ground == line((-2, -.5), (1.5, -.5), (1.5, -.25))
    assert design == (Point(-2, -.5), *BASE, Point(1.5, -.25))
    assert areas(ground, design) == (0, 1 + .25 + .1875)


@pytest.mark.parametrize("data", [
    (), line((-.9, 0), (4, 0)), line((-4, 0), (.9, 0)),
    line((-10, 5), (1, 5), (2, 0)), line((-6, 1), (0, 1), (10, 11)),
    line((-3, -1), (2.99, -1)), line((-10, -2.001), (10, -2.001)),
])
def test_missing_or_one_unreachable_end_aborts_both(data):
    assert BOTH.extend(BASE, data) == ((), BASE)


def test_observed_until_the_hit_is_enough_but_fixed_paths_are_not_cut_short():
    data = line((-2, 1), (2, 1))
    assert BOTH.extend(BASE, data) == (data, (Point(-2, 1), *BASE, Point(2, 1)))
    edges = build_edges(dict(left=dict(path=[[1.01, 0]])))
    assert edges.extend(BASE, data) == ((), BASE)


@pytest.mark.parametrize("spec", [
    None, [], {"other": {}}, {"left": None}, {"right": {"hv": 1}},
    *[{"left": {"path": p}} for p in (False, {}, [0, 1], [[0]], [[.1, 2, 3]], [[0, 0]], [[-1, 0]],
        [[0, 1], [0, 2]], [[1, 1], [1, 1]], [[1, 1], [.5, 0]], [[1, 0], [1, 1], [1, 2]],
        [["1", 1]], [[math.inf, 1]], [[1, math.nan]], [[False, 1]], [[10**500, 1]])],
    *[{"right": {"slope": value}} for value in (None, {}, dict(cut_hv=1), SLOPE | {"extra": 1})],
    *[{"right": {"slope": SLOPE | {k: value}}} for k in SLOPE for value in (0, -1, True, math.inf, "2")],
])
def test_reject_invalid_options(spec):
    with pytest.raises(ValueError):
        build_edges(spec)


def test_reject_invalid_geometry_and_lost_precision():
    edge = build_edges(dict(left=dict(path=[[0, 1]])))
    for base in ((), line((0, 2), (1, 2)), line((-1, 2), (-1, 1), (1, 1))):
        with pytest.raises(ValueError):
            edge.bounds(base)
    with pytest.raises(ValueError):
        BOTH.extend(BASE, line((3, 2), (-3, 2)))
    with pytest.raises(ValueError):
        BOTH.bounds(line((-1, 2), (1e30, 2)))
    with pytest.raises(ValueError):
        BOTH.bounds(BASE, with_slopes="false")
    with pytest.raises(ValueError):
        build_edges(dict(right=dict(path=[[1e-30, 0]]))).extend(BASE, line((-2, 1), (2, 1)))
