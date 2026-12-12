"""합성 단면에서 교점 적분과 별개인 다각형 차집합으로 절토·성토를 검산한다."""
from math import fsum
from random import Random

import pytest
from shapely import Polygon, box

from designcore.model import Point, Section
from designcore.quantity import calculate


def _line(rng, left, right, step):
    """0.1 m 격자에서 꺾임을 뽑고 필요할 때 같은 횡거리에 높이가 다른 점을 넣는다."""
    offsets = set(rng.sample(range(left + 1, right), rng.randint(2, 8)))
    if step is not None:
        offsets.add(step)
    points = []
    for x in (left, *sorted(offsets), right):
        z = rng.randint(-300, 300)
        points.append(Point(x / 10, z / 100))
        if x == step:
            jump = rng.choice((-100, -19, 1, 25, 50))
            points.append(Point(x / 10, (z + jump) / 100))
    return tuple(points)


def _areas(section):
    # 두 선을 같은 깊이까지 닫는다. 양쪽으로 더 긴 지반은 토공선의 폭 안에서만 비교한다.
    def below(points):
        polygon = Polygon([(points[0].offset_m, -10),
                           *((p.offset_m, p.elevation_m) for p in points),
                           (points[-1].offset_m, -10)])
        assert polygon.is_valid
        return polygon

    design = below(section.design)
    ground = below(section.ground).intersection(
        box(section.design[0].offset_m, -10, section.design[-1].offset_m, 10))
    return ground.difference(design).area, design.difference(ground).area


@pytest.mark.parametrize("seed", [2801, 2802, 2803])
def test_random_cross_sections_against_polygon_differences(seed):
    rng = Random(seed)
    sections = []
    distances = []
    station_mm = 30_000
    # 서로 다른 단차, 같은 위치의 단차, 한쪽 단차, 단차 없는 경우를 모두 포함한다.
    steps = [(None, None), (0, 0), (-3, 8), (1, None), (None, -7)]
    for i in range(20):
        face = {5: "before", 6: "after", 13: "before", 14: "after"}.get(i, "single")
        index = i - 1 if face == "after" else i
        delta = 0 if i == 0 or face == "after" else rng.choice([125, 800, 3150, 5000, 20000])
        station_mm += delta
        distances.append(delta / 1000)
        g, d = steps[i % len(steps)]
        left, right = rng.randint(-60, -20), rng.randint(20, 60)
        ground = _line(rng, left - rng.randint(0, 10), right + rng.randint(0, 10), g)
        design = _line(rng, left, right, d)
        sections.append(Section("CL", f"S{index}", station_mm / 1000, face, f"측점 {index}", ground, design))

    result = calculate(sections)
    assert result.rows == calculate(sections, transition_mode="existing_only").rows
    volumes = []
    for i, (section, row) in enumerate(zip(sections, result.rows, strict=True)):
        areas = _areas(section)
        assert row.section == section and not row.issue
        assert (row.cut_m2, row.fill_m2) == pytest.approx(areas, abs=1e-10)
        if i:
            # 누가거리-면적 평면에서 양 끝을 직선으로 이은 도형의 면적은 구간 체적이다.
            dx = distances[i]
            volumes.append(tuple(Polygon([(0, 0), (0, a), (dx, b), (dx, 0)]).area if dx and (a or b) else 0.
                                 for a, b in zip(previous, areas)))
            assert row.length_m == pytest.approx(dx, abs=1e-12)
            assert (row.cut_m3, row.fill_m3) == pytest.approx(volumes[-1], abs=1e-10)
        else:
            assert row.length_m is row.cut_m3 is row.fill_m3 is None
        totals = tuple(fsum(pair[k] for pair in volumes) for k in range(2))
        assert (row.cumulative_cut_m3, row.cumulative_fill_m3) == pytest.approx(totals, abs=1e-9)
        previous = areas


def test_step_at_both_boundaries_uses_inside_heights_only():
    # 토공선 양 끝에서 지반이 수직으로 바뀐다. 바깥쪽 절토 높이는 폭 안으로 이어지지 않는다.
    ground = tuple(Point(x, z) for x, z in [(-3, 7), (-2, 7), (-2, -1), (2, -1), (2, 9), (3, 9)])
    design = (Point(-2, 0), Point(2, 0))
    section = Section("CL", "B", 0, "single", "폭 경계", ground, design)
    row, = calculate([section]).rows
    assert _areas(section) == (0, 4)
    assert (row.cut_m2, row.fill_m2) == (0, 4)


def test_equal_areas_do_not_prove_the_same_transition_at_every_offset():
    # 삼각형의 양 끝은 두 단면 모두 0이다. 두 번째 단면에만 중간 정점을 더 둔다.
    plane = (Point(-2, 0), Point(2, 0))
    a = Section("CL", "A", 3, "single", "시점", (plane[0], Point(0, 2), plane[1]), plane)

    def pair(delta):
        line = (plane[0], Point(-1, -2 - delta), Point(0, -4), Point(1, -2 + delta), plane[1])
        b = Section("CL", "B", 15, "single", "종점", line, plane)
        assert _areas(b) == pytest.approx((0, 8), abs=1e-12)
        result = calculate([a, b])
        assert result.rows == calculate([a, b], transition_mode="existing_only").rows
        assert (result.rows[-1].cut_m3, result.rows[-1].fill_m3) == pytest.approx((24, 48))
        suggestion, = result.suggestions
        return suggestion

    proportional = pair(0)
    assert proportional.station_m == pytest.approx(7)
    assert (proportional.alternative_cut_m3, proportional.alternative_fill_m3) == pytest.approx((8, 32))

    # 양쪽에서 1 mm씩 반대로 바꾸면 총면적은 같지만 전환 위치는 하나로 정할 수 없다.
    ambiguous = pair(.001)
    assert ambiguous.station_m is ambiguous.alternative_cut_m3 is ambiguous.alternative_fill_m3 is None
