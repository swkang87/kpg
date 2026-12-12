"""합성 접선과 도형으로 종곡선, 표준횡단, 기존 포장 제거를 검산한다."""
import math

import pytest

from designcore.model import Point, Section
from designcore.quantity import calculate
from designcore.road import build_profile, make_template


def rows(*points):
    return [dict(zip(("station_m", "elevation_m", "curve_length_m"), p)) for p in points]


def line(*pairs):
    return tuple(Point(*p) for p in pairs)


def test_sharp_grade_break_preserves_vpi_and_negative_heights():
    source = rows((10, -2), (14, 1, 0), (34, -10))
    p = build_profile(source)
    source[1]["elevation_m"] = 100
    assert (p.start_sta_m, p.end_sta_m) == (10, 34)
    assert [p.at(s) for s in (10, 12, 14, 24, 34)] == [-2, -.5, 1, -4.5, -10]


@pytest.mark.parametrize("sign", (1, -1))
def test_crest_and_sag_against_parabola_from_first_tangent(sign):
    # 접선 경사 +4%, -2%. 접점 71과 131, 최고점 111은 교점 101과 다르다.
    profile = build_profile(rows((1, 0), (101, sign*4, 60), (201, sign*2)))
    assert profile.at(101) == sign * 3.55
    assert profile.at(111) == sign * 3.6
    for s in range(1, 202):
        x = s - 71
        if x < 0:
            expected = .04 * (s - 1)
        elif x <= 60:
            expected = 2.8 + .04*x - .0005*x*x
        else:
            expected = 2 + .02*(201 - s)
        assert profile.at(s) == pytest.approx(sign * expected, abs=1e-12)


def test_curves_can_touch_each_other_and_the_endpoints():
    p = build_profile(rows((0, 0), (.1, 1, .2), (.4, 1, .4), (.6, -1)))
    assert [p.at(s) for s in (0, .1, .2, .4, .6)] == [0, .75, 1, .5, -1]
    with pytest.raises(ValueError, match="겹치"):
        build_profile(rows((0, 0), (.1, 1, .2), (.4, 1, .40001), (.7, -1)))


@pytest.mark.parametrize("s", [None, True, "2", math.nan, math.inf, 10**500,
                               math.nextafter(1, 0), math.nextafter(3, 4)])
def test_no_extrapolation(s):
    with pytest.raises(ValueError, match="측점"):
        build_profile(rows((1, 0), (3, 6))).at(s)


@pytest.mark.parametrize("raw", [
    None, {}, [], "bad", rows((0, 1)), [{}, {}], rows((1, 2), (3,)),
    [*rows((0, 0)), dict(station_m=1, elevation_m=1, vcl=5)],
    rows((-1, 0), (2, 3)), rows((1, 0), (1, 2)), rows((2, 0), (1, 0)),
    rows((0, 1, 2), (10, 3)), rows((0, 1), (10, 3, 2)),
    rows((0, 1), (10, 3, -1), (20, 0)), rows((0, 1), (10, 3, 2), (20, 5)),
    rows((0, 0), (5, 1, 11), (20, 1)), rows((0, 0), (15, 1, 11), (20, 1)),
    rows((0, 1), (2, 10**500)), rows((True, 1), (2, 3)), rows((0, 1), (2, math.inf)),
    *[rows((0, 1), (5, 3, length), (20, 2)) for length in (None, False, math.nan, "2")],
])
def test_profile_rejects_invalid_or_degenerate_values(raw):
    with pytest.raises(ValueError):
        build_profile(raw)


def template(**options):
    return dict(left=dict(width_m=2, slope_pct=1, extension_m=.6),
                right=dict(width_m=4, slope_pct=-1.5), pavement_m=.3) | options


def test_asymmetric_outward_slopes_and_level_extensions_only_on_bottom():
    source = template()
    t = make_template(source)
    source["left"].clear()
    assert t.right.extension_m == 0 and t.removal is None
    assert t.surface(1) == line((-2, 1.02), (0, 1), (4, .94))
    assert t.design(1) == line((-2.6, .72), (-2, .72), (0, .7), (4, .64))
    original = line((-7, 1), (7, 0))
    assert t.strip(original) == original
    flat = dict(width_m=.1, slope_pct=0, extension_m=.2)
    both = make_template(template(left=flat, right=flat, pavement_m=0))
    assert both.design(-1) == line((-.3, -1), (-.1, -1), (0, -1), (.1, -1), (.3, -1))


def removal(a=1, b=2, depth=.25):
    return dict(left_m=a, right_m=b, depth_m=depth)


def test_removal_splits_one_inclined_segment_twice_and_keeps_source_rows():
    t = make_template(template(removal=removal()))
    ground = (Point(-4, 0, "S", 5, 10), Point(4, 4, "S", 6, 20))
    out = t.strip(ground)
    assert [(p.offset_m, p.elevation_m) for p in out] == [
        (-4, 0), (-1, 1.5), (-1, 1.25), (2, 2.75), (2, 3), (4, 4)]
    assert [p.point_seq for p in out] == list(range(1, 7))
    assert [p.source_row for p in out] == [5, 0, 0, 0, 0, 6]
    assert ground[-1] == Point(4, 4, "S", 6, 20)
    # 3 m 구간에서 0.25 m가 제거됐다. 원래 지반을 비교선으로 써서 면적을 검산한다.
    row, = calculate([Section("R", "A", 0, "single", "A", ground, out)]).rows
    assert (row.cut_m2, row.fill_m2) == (.75, 0)


def test_wall_limits_at_both_boundaries_and_inside():
    ground = line((-4, 8), (-1, 8), (-1, 6), (0, 5), (0, 9), (2, 9), (2, 7), (5, 7))
    t = make_template(template(removal=removal()))
    assert t.strip(ground) == line(
        (-4, 8), (-1, 8), (-1, 5.75), (0, 4.75), (0, 8.75), (2, 8.75), (2, 7), (5, 7))
    # 양 끝 단차가 철거 깊이와 같으면 중복 정점이 남지 않는다.
    raised = line((-4, 1), (-1, 1), (-1, 1.25), (2, 1.25), (2, 1), (4, 1))
    assert t.strip(raised) == line((-4, 1), (-1, 1), (2, 1), (4, 1))


def test_one_sided_removal_clips_to_observed_domain_without_extrapolation():
    t = make_template(template(removal=removal(0, 6)))
    assert t.strip(()) == ()
    assert t.strip(line((-1, 1), (0, 1), (2, 1))) == line((-1, 1), (0, 1), (0, .75), (2, .75))
    assert t.strip(line((0, 0), (0, 1), (6, 1), (6, 0))) == line((0, 0), (0, .75), (6, .75), (6, 0))
    assert t.strip(line((-1, 1), (0, 1))) == line((-1, 1), (0, 1))
    assert t.strip(line((0, 1), (6, 1))) == line((0, .75), (6, .75))


@pytest.mark.parametrize("raw", [
    None, [], {}, template(extra=0), template(pavement_m=-1), template(pavement_m=False),
    template(left=None), template(left={"width_m": 1}), template(right={"slope_pct": -2}),
    *[template(left=template()["left"] | override) for override in (
        dict(width_m=0), dict(width_m=-1), dict(slope_pct=math.inf), dict(extension_m=-1),
        dict(extension_m="1"), dict(unknown=0))],
    *[template(removal=r) for r in (None, {}, removal() | {"extra": 1}, removal(-1), removal(1, -1),
                                     removal(0, 0), removal(depth=0), removal(depth=-1), removal(depth=math.nan))],
])
def test_invalid_template(raw):
    with pytest.raises(ValueError):
        make_template(raw)


def test_invalid_ground_fh_and_unrepresentable_height():
    t = make_template(template(removal=removal()))
    for ground in [None, (Point(1, 2),), line((1, 1), (0, 2)), line((-1, 1), (1, 2), (1, 2))]:
        with pytest.raises(ValueError):
            t.strip(ground)
    for fh in ("0", False, math.nan, 10**500):
        with pytest.raises(ValueError):
            t.design(fh)
    with pytest.raises(ValueError):
        make_template(template(pavement_m=1e308)).design(-1e308)


def test_nonzero_dimensions_cannot_silently_disappear():
    with pytest.raises(ValueError, match="접점"):
        build_profile(rows((0, 1), (5, 2, 1e-30), (10, 1)))
    with pytest.raises(ValueError, match="두께"):
        make_template(template(pavement_m=1e-30)).design(2)
    with pytest.raises(ValueError, match="경사"):
        make_template(template(left=dict(width_m=1, slope_pct=1e-30))).surface(2)
    with pytest.raises(ValueError, match="연장"):
        make_template(template(left=dict(width_m=1, slope_pct=0, extension_m=1e-30))).design(2)
    with pytest.raises(ValueError, match="철거"):
        make_template(template(removal=removal(depth=1e-30))).strip(line((-2, 2), (2, 2)))
