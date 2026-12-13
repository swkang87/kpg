"""합성 횡단의 폐합 경계와 두 선 아래의 독립 다각형 차집합을 대조한다."""
from math import fsum
from random import Random

import pytest
from shapely import Polygon, box, union_all

from designcore.section_regions import areas, regions

pytestmark = pytest.mark.unit


def _verify(ground, design):
    def below(line):
        return Polygon([(line[0][0], -100), *line, (line[-1][0], -100)])

    exposed = below(ground).intersection(box(design[0][0], -100, design[-1][0], 100))
    planned = below(design)
    result = regions(ground, design)
    assert set(result) == {"cut", "fill"}
    for key, area, reference in zip(("cut", "fill"), areas(ground, design),
                                    (exposed - planned, planned - exposed), strict=True):
        faces = []
        for ring in result[key]:
            assert len(set(map(tuple, ring))) == len(ring) >= 3
            polygon = Polygon(ring)
            assert polygon.is_valid and polygon.exterior.is_ccw
            faces.append(polygon)
        assert fsum(p.area for p in faces) == pytest.approx(area, abs=1e-12)
        assert union_all(faces).symmetric_difference(reference).area < 1e-12
    return result


def test_crossings_and_unequal_knots():
    ground = [[-1, 51], [1, 51], [3, 51]]
    design = [[0, 50], [1, 53], [1.5, 51.5], [2, 50]]
    result = _verify(ground, design)
    cut1, cut2 = result["cut"]
    fill, = result["fill"]
    assert [1/3, 51] in cut1 and [1/3, 51] in fill
    assert [5/3, 51] in cut2 and [5/3, 51] in fill
    assert [1.5, 51.5] in fill
    assert fsum(Polygon(r).area for r in result["cut"]) == pytest.approx(1/3)
    assert Polygon(fill).area == pytest.approx(4/3)


def test_step_at_both_outer_limits_uses_only_interior_levels():
    ground = [[-2, 10], [-1, 10], [-1, 7], [0, 7], [0, 3], [1, 3], [1, -10], [2, -10]]
    design = [[-1, 5], [0, 5], [0, 4], [1, 4]]
    result = _verify(ground, design)
    assert result["cut"] == [[[-1, 5], [0, 5], [0, 7], [-1, 7]]]
    assert result["fill"] == [[[0, 3], [1, 3], [1, 4], [0, 4]]]
    assert areas(ground, design) == (2, 1)


@pytest.mark.parametrize("shift, count", [(1, 1), (2, 2), (3, 2)])
def test_join_only_where_the_sides_share_a_positive_height(shift, count):
    bottom = [[0, 0], [1, 0], [1, shift], [2, shift]]
    top = [[x, z+2] for x, z in bottom]
    for ground, design, role in [(bottom, top, "fill"), (top, bottom, "cut")]:
        pieces = _verify(ground, design)[role]
        assert len(pieces) == count
        vertices = [p for ring in pieces for p in ring]
        assert all(v in vertices for v in bottom + top)


def test_tangency_and_coincident_run_do_not_form_pinched_faces():
    ground = [[0, 1], [1, 0], [2, 1], [3, 0], [4, 0], [5, 1]]
    design = [[0, 0], [5, 0]]
    pieces = _verify(ground, design)
    assert [Polygon(r).area for r in pieces["cut"]] == [.5, 1, .5]
    assert pieces["fill"] == []
    level = [[0, 100.1], [.5, 100.2], [1, 100.3]]
    assert regions(level, level[::2]) == {"cut": [], "fill": []}


def test_rounding_a_shared_vertex_does_not_create_a_self_touching_ring():
    ground = [[0, 31], [.1, 30], [1, 31]]
    design = [[0, 30], [1, 29.999999999999996]]
    # 0.1 m에서 계산한 두 표고의 차이가 실수 변환 때 사라진다.
    first, second = _verify(ground, design)["cut"]
    assert [.1, 30] in first and [.1, 30] in second
    assert areas(ground, design) == (.500000000000002, 0)


def test_no_tolerance_on_shallow_or_tight_bends():
    ground = [[0, 0], [1, 0], [1.000000001, .000001], [1.000000002, 0], [2, 0]]
    design = [[0, 0], [2, 0]]
    ring, = regions(ground, design)["cut"]
    assert ground[2] in ring
    assert areas(ground, design) == (1e-15, 0)
    assert Polygon(ring).area == pytest.approx(1e-15, rel=1e-7, abs=0)


@pytest.mark.parametrize("invalid", [
    None, [], [[0, 0]], [[0, 0], [0, 1]], [[0, 1], [0, 1], [1, 2]],
    [[1, 0], [0, 0]], [[0, 0], [1, float("nan")]], [[0, 0], [1, True]],
    [[0, 1], [1, 2, 3]], [[0, 0], [1, 0], [1, 1], [1, 2], [2, 1]],
])
def test_invalid_line_never_looks_like_zero_area(invalid):
    normal = [[0, 0], [2, 0]]
    for calculate in (regions, areas):
        for g, d in ((normal, invalid), (invalid, normal)):
            with pytest.raises(ValueError):
                calculate(g, d)


def test_partial_coverage_cannot_be_integrated():
    for calculate in (regions, areas):
        with pytest.raises(ValueError, match="전체 폭"):
            calculate([[0, 0], [1, 0]], [[0, 0], [1.1, 1]])


def test_random_piecewise_lines_against_polygon_overlay():
    rng = Random(48)

    def line(width):
        knots = sorted(rng.sample(range(-width+1, width), 6))
        step = rng.choice(knots)
        result = []
        for x in (-width, *knots, width):
            z = rng.randint(-10, 10)
            result.append([x/10, z/10])
            if x == step:
                result.append([x/10, (z+rng.choice([-9, -1, 3, 12]))/10])
        return result

    for _ in range(30):
        _verify(line(20), line(15))
