"""합성 지반·토공선의 공종별 단면적을 손계산과 독립 도형 연산으로 대조한다."""
import math
from random import Random

import pytest
from shapely import Polygon, box

from designcore.model import Point, Section
from designcore.quantity import calculate
from designcore.road import make_template
from designcore.road_items import build_items


def template(removal=None, left=(2, 0), right=(2, 0)):
    raw = dict(left=dict(width_m=left[0], extension_m=left[1], slope_pct=-2),
               right=dict(width_m=right[0], extension_m=right[1], slope_pct=3),
               pavement_m=.25)
    if removal:
        a, b, d = removal
        raw["removal"] = dict(left_m=a, right_m=b, depth_m=d)
    return make_template(raw)


def line(*coords):
    return tuple(Point(x, z) for x, z in coords)


def checked(items, t, ground, design):
    area = items.areas(t, ground, design)
    section = Section("A", "X", 0, "single", "X", items.strip(t, ground), design)
    row, = calculate([section]).rows
    assert area["cut_m2"] == row.cut_m2
    assert area["fill_m2"] == row.fill_m2
    if row.fill_m2 is not None and items.subgrade_m:
        assert area["subgrade_m2"] + area["embankment_m2"] == pytest.approx(row.fill_m2)
    return area


def test_slopes_are_embankment_but_bottom_extensions_are_in_subgrade():
    items = build_items({"topsoil_m": .1, "subgrade_m": .4})
    t = template((1, 2, .3), (2, .5), (3, .5))
    ground = line((-8, 10), (8, 10))
    design = line((-4, 10), (-2.5, 11), (3.5, 11), (5, 10))
    # 포장 폭 5, 저면 6, 토공선 9, 조사 폭 16. 최초 성토 7.5에 철거 .9와 표토 .6이 더해진다.
    expected = dict(pavement_m2=1.25, removal_m2=.9, topsoil_m2=.6, cut_m2=0,
                    fill_m2=9, subgrade_m2=2.4, embankment_m2=6.6)
    assert checked(items, t, ground, design) == pytest.approx(expected, abs=1e-14, rel=0)
    assert items.review_notes == ()


@pytest.mark.parametrize("direction", [-1, 1])
def test_intersections_with_cut_and_bottom_of_subgrade_inside_one_span(direction):
    items = build_items({"subgrade_m": .5})
    ground = line((-2, direction*2), (2, -direction*2))
    area = checked(items, template(), ground, line((-2, 0), (2, 0)))
    assert area == dict(pavement_m2=1, removal_m2=0, topsoil_m2=0,
                        cut_m2=2, fill_m2=2, subgrade_m2=.875, embankment_m2=1.125)


def test_single_side_clipping_and_thicker_topsoil_than_pavement():
    t = template((0, 6, .1))
    ground = line((-2, 2), (2, 2))
    items = build_items({"topsoil_m": .2, "subgrade_m": .3})
    assert items.strip(t, ground) == line((-2, 1.8), (0, 1.8), (0, 1.9), (2, 1.9))
    area = checked(items, t, ground, line((-2, 2), (2, 2)))
    assert area["fill_m2"] == area["subgrade_m2"] == pytest.approx(.6, abs=1e-14)
    assert area["topsoil_m2"] == .4 and area["removal_m2"] == .2
    assert area["embankment_m2"] == 0


def test_wall_cancellation_and_original_identifiers():
    t = template((1, 1, .3))
    items = build_items({"topsoil_m": .1})
    raw = [(-2, 1), (-1, 1), (-1, 1.2), (0, 1.2), (0, 3), (2, 3)]
    ground = tuple(Point(x, z, "G", i+10, i+1) for i, (x, z) in enumerate(raw))
    result = items.strip(t, ground)
    assert [(p.offset_m, p.elevation_m) for p in result] == [
        (-2, .9), (-1, .9), (0, .9), (0, 2.7), (1, 2.7), (1, 2.9), (2, 2.9)]
    assert [p.source_row for p in result] == [10, 11, 13, 14, 0, 0, 15]
    assert [p.point_seq for p in result] == list(range(1, 8))
    assert [(p.offset_m, p.elevation_m) for p in ground] == raw


def test_equal_depths_and_no_pavement_do_not_create_steps():
    items = build_items({"topsoil_m": .25, "subgrade_m": .25})
    ground = line((-2, 1), (2, 3))
    for t in (template(), template((1, 1, .25))):
        assert items.strip(t, ground) == line((-2, .75), (2, 2.75))
        area = checked(items, t, ground, ground)
        assert area["removal_m2"] + area["topsoil_m2"] == 1
        assert area["fill_m2"] == area["subgrade_m2"] == 1


@pytest.mark.parametrize("settings", [{}, {"subgrade_m": 0, "topsoil_m": 0}])
def test_original_removal_only_and_optional_work_not_claimed(settings):
    t = template((1, 2, .2))
    items = build_items(settings)
    ground = line((-2, 4), (2, 4))
    assert len(items.review_notes) == 2
    assert items.strip(t, ground) == t.strip(ground)
    area = checked(items, t, ground, ground)
    assert area["fill_m2"] == area["removal_m2"] == .6
    assert area["topsoil_m2"] == 0
    assert area["subgrade_m2"] is area["embankment_m2"] is None


def test_missing_data_is_not_zero_and_optional_clipped_ground_is_authoritative():
    items = build_items({"topsoil_m": .1, "subgrade_m": .5})
    t, full, partial = template(), line((-2, 4), (2, 4)), line((-1, 4), (2, 4))
    assert items.strip(t, ()) == ()
    missing = dict(pavement_m2=1, removal_m2=None, topsoil_m2=None,
                   cut_m2=None, fill_m2=None, subgrade_m2=None, embankment_m2=None)
    for ground, design in (((), full), (full, ()), (partial, full)):
        assert checked(items, t, ground, design) == missing
    assert items.areas(t, full, full, stripped=()) == missing
    assert items.areas(t, full, full, stripped=items.strip(t, full)) == items.areas(t, full, full)


def test_mixed_fill_and_cut_with_vertical_ditch_against_polygon_difference():
    rng = Random(134)
    items = build_items({"topsoil_m": .15, "subgrade_m": .6})
    t = template((1, 2, .4), (2, .5), (2, .75))
    for _ in range(35):
        z = rng.randrange(-20, 20) / 10
        design = [(-5, 0), (-3, z), (-3, z-1), (-2.5, z-1), (-2.5, z),
                  (0, .8), (2.75, .5), (5, 0)]
        ground = [(x, rng.randrange(-20, 20)/10) for x in (-5, -2, -1, 0, 0, 3, 5)]
        if ground[4] == ground[3]:
            ground.pop(4)
        area = checked(items, t, line(*ground), line(*design))

        # 세 구역에서 원지반 다각형을 각각 평행이동한 다음 독립적으로 합친다.
        def shape(points, shift):
            return Polygon([(-5, -10), *((x, y-shift) for x, y in points), (5, -10)])

        inside = box(-1, -15, 2, 10)
        g = (shape(ground, .4) & inside) | (shape(ground, .15) - inside)
        d = shape(design, 0)
        fill = d - g
        grade = (fill - shape(design, .6)) & box(-2.5, -15, 2.75, 10)
        assert area == pytest.approx(dict(pavement_m2=1, removal_m2=1.2, topsoil_m2=1.05,
                                          cut_m2=(g-d).area, fill_m2=fill.area, subgrade_m2=grade.area,
                                          embankment_m2=(fill-grade).area), abs=1.e-11, rel=0)


@pytest.mark.parametrize("raw", [
    None, 1, "0", [], {"subgrade": 1},
    *[{key: v} for key in ("topsoil_m", "subgrade_m")
      for v in (None, "1", False, True, -1, math.inf, math.nan, 10**500)],
])
def test_invalid_settings(raw):
    with pytest.raises(ValueError, match="work_items"):
        build_items(raw)


def test_precision_failures_do_not_become_zero():
    t = template()
    ground = line((-2, 1), (2, 1))
    with pytest.raises(ValueError, match="깊이"):
        build_items({"topsoil_m": 1.e-30}).strip(t, ground)
    with pytest.raises(ValueError):
        build_items({"topsoil_m": .1}).strip(t, line((1, 1), (0, 1)))
    with pytest.raises(ValueError):
        build_items({}).areas(t, line((-2, -1.e308), (2, -1.e308)), ground)


def test_thin_wedge_under_subgrade_is_preserved_before_rounding():
    items = build_items({"subgrade_m": 1})
    area = checked(items, template(), line((-2, 0), (2, -1.000000001)), line((-2, 0), (2, 0)))
    # 노상 아래의 극소 삼각형은 총성토와 노상 면적을 각각 반올림한 뒤 빼면 사라진다.
    assert area["embankment_m2"] == pytest.approx(2e-18 / 1.000000001, rel=1.e-14, abs=0)


def test_pavement_geometry_and_work_remain_distinct_when_ground_is_cut():
    t = template((2, 2, .2))
    items = build_items({"topsoil_m": .1, "subgrade_m": .5})
    result = checked(items, t, line((-2, 4), (2, 4)), t.design(3.25))
    # 좌우 끝 저면고는 각각 2.96, 3.06이고 중앙은 3이다.
    assert result["cut_m2"] == pytest.approx(.84 + .8 + .8 + .74)
    assert result["fill_m2"] == result["subgrade_m2"] == result["embankment_m2"] == 0
    assert result["removal_m2"] == .8 and result["topsoil_m2"] == 0
    assert result["pavement_m2"] == 1
