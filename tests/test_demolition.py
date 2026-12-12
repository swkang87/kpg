"""합성 횡단. 원지반, 실제 폐기물과 두 토공 공제 방식의 차이를 검산한다."""
from copy import deepcopy
from random import Random

import pytest
from shapely import Polygon, box
from shapely.affinity import translate

from designcore.demolition import calculate
from designcore.model import Point
from designcore.road import make_template
from designcore.road_items import build_items
from designcore.work_items import interval


pytestmark = pytest.mark.unit
POST, CLIP = "post_demo_ground", "cut_clip_only"


def strip(a=-3, b=3, depth=.2):
    return dict(start_m=a, end_m=b, depth_m=depth)


def section(**kwargs):
    data = dict(ground=[[-3, 100], [3, 100]], design=[[-3, 99], [3, 99]],
                mode=POST, strips=[strip()], ground_state="pre_demo")
    return calculate(**(data | kwargs))


def amount(row, key):
    # 일정한 두 단면 사이 10 m의 양단면평균값
    return interval(row[key], row[key], 10, 6)


@pytest.mark.parametrize("mode", [POST, CLIP])
def test_15a_area_volume_and_no_double_topsoil(mode):
    row = section(mode=mode, topsoil_m=.1)
    assert not row["issues"] and not row["warnings"]
    assert amount(row, "demo_width_m") == 60
    assert row["waste_m2"] == row["deduction_m2"] == row["cut_deduction_m2"] == 1.2
    assert amount(row, "waste_m2") == 12
    assert amount(row, "topsoil_m2") == 0
    assert row["cut_m2"] == 4.8 and row["fill_m2"] == 0
    assert row["stripped"] == [[-3, 99.8], [3, 99.8]]


def test_15b_right_strip_and_wider_survey():
    source = [[-9, 100], [0, 100], [7, 100]]
    original = deepcopy(source)
    row = section(ground=source, strips=[strip(1, 4)])
    assert row["demo_width_m"] == 2
    assert amount(row, "waste_m2") == 4
    assert row["stripped"] == [[-3, 100], [0, 100], [1, 100], [1, 99.8], [3, 99.8]]
    assert row["ground"] == [[-3, 100], [0, 100], [3, 100]]
    assert row["cut_m2"] == 5.6
    assert source == original
    exposed = section(ground=source, strips=[strip(1, 4)], topsoil_m=.05)
    assert exposed["topsoil_m2"] == .2
    assert exposed["cut_m2"] == 5.4


def test_15e_waste_and_deduction_diverge_at_design():
    design = [[-3, 99.9], [3, 99.9]]
    post, clip = [section(design=design, mode=mode) for mode in (POST, CLIP)]
    for row in (post, clip):
        assert row["issues"] == []
        assert amount(row, "waste_m2") == 12
        assert amount(row, "cut_deduction_m2") == 6
        assert amount(row, "cut_m2") == 0
        assert row["penetration_m"] == .1
    assert amount(post, "deduction_m2") == 12
    assert amount(post, "fill_m2") == 6
    assert amount(clip, "deduction_m2") == 6
    assert amount(clip, "fill_m2") == 0
    assert "0.1 m" in clip["warnings"][0]
    assert post["stripped"] == clip["stripped"]


@pytest.mark.parametrize("sign", [-1, 1])
def test_cut_fill_crossing_and_depth_crossing_in_one_span(sign):
    raw = [[-2, -2*sign], [2, 2*sign]]
    args = dict(ground=raw, design=[[-2, 0], [2, 0]], strips=[strip(-2, 2, 1)])
    post, clip = [section(mode=m, **args) for m in (POST, CLIP)]
    assert post["cut_m2"] == clip["cut_m2"] == .5
    assert post["fill_m2"] == 4.5 and clip["fill_m2"] == 2
    assert clip["deduction_m2"] == 1.5
    assert post["waste_m2"] == clip["waste_m2"] == 4
    assert clip["penetration_m"] == 1


def test_multiple_strips_and_walls_use_each_side_once():
    original = [[-3, 3], [-1, 3], [-1, 3.3], [0, 3.3], [0, 3.5], [1, 3.5],
                [1, 3], [3, 3]]
    bands = [strip(2, 4, .25), strip(-1, 0, .4), strip(0, 1, .3)]
    design = [[-3, 0], [0, 0], [0, 1], [3, 1]]
    row = section(ground=original, design=design, strips=bands, topsoil_m=.1)
    # -1에서 원래 0.3 단차가 사라지고 0에서는 양쪽 철거 깊이가 다르다.
    assert row["stripped"] == [[-3, 2.9], [-1, 2.9], [0, 2.9], [0, 3.2], [1, 3.2],
                               [1, 2.9], [2, 2.9], [2, 2.75], [3, 2.75]]
    assert row["ground"] == original and row["design"] == design
    assert row["demo_width_m"] == 3
    assert row["topsoil_m2"] == .3 and row["waste_m2"] == .95
    assert row["cut_m2"] == pytest.approx(14.55)
    assert section(ground=original, design=design, strips=bands[::-1], topsoil_m=.1) == row


def test_centered_strip_agrees_with_existing_road_items():
    ground = tuple(Point(x, z) for x, z in [(-3, 0), (-1, 2), (-1, 1), (0, 2), (3, -1)])
    design = (Point(-3, 1), Point(3, 1))
    opts = dict(width_m=3, slope_pct=0)
    template = make_template(dict(left=opts, right=opts, pavement_m=0,
                                  removal=dict(left_m=1, right_m=2, depth_m=.3)))
    old = build_items({"topsoil_m": .18}).areas(template, ground, design)
    row = section(ground=ground, design=design, strips=[strip(-1, 2, .3)], topsoil_m=.18)
    assert row["waste_m2"] == old["removal_m2"]
    for key in ("cut_m2", "fill_m2", "topsoil_m2"):
        assert row[key] == pytest.approx(old[key])


def test_optional_slope_recalculates_actual_footprint_and_rejects_missing_hit():
    edges = {s: dict(slope=dict(cut_hv=1, fill_hv=1, max_width_m=4)) for s in ("left", "right")}
    args = dict(ground=[[-8, 2], [8, 2]], design=[[-1, 0], [1, 0]],
                strips=[strip(-7, 7, 1)], edges=edges)
    post, clip = [section(mode=m, **args) for m in (POST, CLIP)]
    assert post["design"] == [[-2, 1], [-1, 0], [1, 0], [2, 1]]
    assert clip["design"] == [[-3, 2], [-1, 0], [1, 0], [3, 2]]
    assert post["demo_width_m"] == 4 and clip["demo_width_m"] == 6
    assert post["cut_m2"] == clip["cut_m2"] == 3
    assert post["cut_deduction_m2"] == 4 and clip["cut_deduction_m2"] == 5
    assert post["fill_m2"] == clip["fill_m2"] == 0
    failed = section(**(args | dict(ground=[[-3, 2], [1.5, 2]])))
    assert failed["issues"] and failed["waste_m2"] is None and failed["cut_m2"] is None


def test_first_slope_contact_on_wall_keeps_ditch():
    edges = {"right": dict(path=[[0, -.5], [.5, -.5], [.5, 0]],
                           slope=dict(cut_hv=1, fill_hv=1, max_width_m=4))}
    row = section(ground=[[-2, 2], [2, 2], [2, 0], [4, 3]], design=[[-1, 0], [1, 0]],
                  edges=edges, strips=[strip(-1, 1, .2)])
    assert row["design"] == [[-1, 0], [1, 0], [1, -.5], [1.5, -.5], [1.5, 0], [2, .5]]
    assert row["stripped"][-2:] == [[2, 2], [2, .5]]
    assert row["demo_width_m"] == 2 and row["waste_m2"] == .4


@pytest.mark.parametrize("changes", [
    {"strips": None}, {"strips": [{"start_m": 0, "end_m": 2}]},
    {"strips": [strip(None, 3)]}, {"strips": [strip(), strip(1, 4)]},
    {"ground_state": "unknown"}, {"ground_state": "post_demo"}, {"ground_state": None},
    {"design": []}, {"ground": []}, {"ground": [[-1, 3], [4, 3]]},
    {"ground": [[-3, 3], None, [4, 3]]}, {"ground": [[-3, 3], [0, None], [4, 3]]},
])
def test_incomplete_section_is_held(changes):
    result = section(**changes)
    assert result["issues"]
    for key in ("waste_m2", "demo_width_m", "cut_m2", "fill_m2", "deduction_m2",
                "penetration_m", "topsoil_m2", "cut_deduction_m2"):
        assert result[key] is None


@pytest.mark.parametrize("changes", [
    {"mode": "guess"}, {"ground_state": "guess"}, {"topsoil_m": -1},
    {"strips": [strip(3, 0)]}, {"strips": [strip(1, 1)]}, {"strips": [strip(depth=0)]},
    {"strips": [strip(depth=True)]}, {"strips": [strip(depth=float("nan"))]},
    {"ground": [[-3, 1], [0, 1], [0, 2], [0, 1], [3, 3]]},
])
def test_bad_spec_rejected(changes):
    with pytest.raises(ValueError):
        section(**changes)


def test_random_strips_independent_polygon_integrals():
    rng = Random(112)
    footprints = [box(-2.5, -10, -.55, 10), box(.25, -10, 3, 10)]
    for _ in range(12):
        raw = [[x, rng.uniform(-2, 2)] for x in (-3, -1, .2, 1.6, 3)]
        design = [[x, rng.uniform(-1, 1)] for x in (-3, -.7, .5, 3)]
        soil = Polygon([*raw, (3, -8), (-3, -8)])
        base = Polygon([*design, (3, -8), (-3, -8)])
        depths = [.22, .37]
        waste = [soil.difference(translate(soil, yoff=-d)).intersection(area)
                 for d, area in zip(depths, footprints)]
        top = soil.difference(translate(soil, yoff=-.13)).difference(footprints[0]).difference(footprints[1])
        before = soil.difference(top)
        after = before.difference(waste[0]).difference(waste[1])
        for mode in (POST, CLIP):
            row = section(ground=raw, design=design, mode=mode, topsoil_m=.13,
                          strips=[strip(-2.5, -.55, .22), strip(.25, 3, .37)])
            assert row["cut_m2"] == pytest.approx(after.difference(base).area, abs=1e-12)
            assert row["fill_m2"] == pytest.approx(base.difference(after if mode == POST else before).area,
                                                   abs=1e-12)
            assert row["cut_deduction_m2"] == pytest.approx(sum(w.difference(base).area for w in waste),
                                                            abs=1e-12)


def test_repeating_interpolated_height_never_makes_phantom_fill():
    # 횡거리 0의 지반고는 100 + 1/3. 이 보간값을 반올림하면 3e-15 ㎡ 성토가 생긴다.
    row = section(ground=[[-1, 100], [2, 101]], design=[[-1, 99.9], [2, 100.9]],
                  strips=[strip(0, 2, .1)])
    assert row["cut_m2"] == .1
    assert row["fill_m2"] == 0
    assert row["cut_deduction_m2"] == row["waste_m2"] == .2


def test_empty_strips_or_outside_only_and_known_post_surface():
    plain = section(strips=[], edges={}, ground_state="post_demo")
    assert plain["waste_m2"] == 0 and plain["cut_m2"] == 6
    outside = section(strips=[strip(-7, -3), strip(3, 5)], topsoil_m=.1)
    assert outside["waste_m2"] == 0 and outside["topsoil_m2"] == .6
    assert outside["cut_m2"] == 5.4


@pytest.mark.parametrize("reverse", [False, True])
def test_vertical_wall_middle_observations_are_preserved(reverse):
    from designcore.earthwork_compare import compare_section
    from designcore.geometry import profile
    from designcore.model import Section

    raw = [[-2, 5], [0, 5], [0, 4], [0, 3], [2, 3]]
    design = [[-2, 2], [2, 2]]
    if reverse:
        raw = [[-x, z] for x, z in reversed(raw)]
    row = section(ground=raw, design=design, strips=[strip(-2, 2, .25)])
    assert row["issues"] == []
    assert row["ground"] == raw
    assert row["stripped"] == [[x, z if z == 4 else z-.25] for x, z in raw]
    assert row["cut_m2"] == 7 and row["fill_m2"] == 0
    before = dict(ground=raw, lower=design, bounds=[-2, 2])
    comparison = compare_section(before, dict(before, ground=row["stripped"]))
    assert comparison["original_m2"] == 8
    assert comparison["kpg_m2"] == 7 and comparison["delta_m2"] == -1
    assert not comparison["issues"]
    # 이전 도로 계산의 기본 검증은 같은 횡거리에 두 점까지만 허용한다.
    source = Section("", "", 0, "single", "", tuple(Point(*p) for p in raw),
                     tuple(Point(*p) for p in design))
    with pytest.raises(ValueError, match="두 개"):
        profile(source)


def test_chains_at_both_limits_and_in_lower_line():
    raw = [[-1, 9], [-1, 8], [-1, 7], [1, 7], [1, 6], [1, 5], [1, 4]]
    bottom = [[-1, 3], [0, 3], [0, 2], [0, 1], [1, 1]]
    row = section(ground=raw, design=bottom, strips=[strip(-.5, .5)], topsoil_m=.1)
    assert row["ground"] == raw
    assert row["design"] == bottom
    assert row["stripped"][:3] == [[-1, 8.9], [-1, 8], [-1, 6.9]]
    assert row["stripped"][-4:] == [[1, 6.9], [1, 6], [1, 5], [1, 3.9]]
    assert row["cut_m2"] == 9.7


@pytest.mark.parametrize("levels", [[5, 4, 5], [3, 4, 4], [6, 5, 4, 5], [3, 3, 4]])
def test_doubled_back_or_duplicate_points_still_rejected(levels):
    from designcore.earthwork_compare import compare_section

    raw = [[-2, 5], *[[0, z] for z in levels], [2, 3]]
    design = [[-2, 2], [2, 2]]
    with pytest.raises(ValueError, match="중복|왕복"):
        section(ground=raw, design=design)
    data = dict(ground=raw, lower=design, bounds=[-2, 2])
    with pytest.raises(ValueError, match="중복|왕복"):
        compare_section(data, data)


def test_ambiguous_wall_after_lowering_or_extension_is_held():
    raw = [[-2, 5], [0, 5], [0, 4], [0, 3], [2, 3]]
    args = dict(ground=raw, design=[[-1, 2], [1, 2]])
    for extra in (dict(strips=[strip(-2, 0, 1)]),
                  dict(edges={"left": {"slope": dict(cut_hv=1, fill_hv=1, max_width_m=5)}})):
        row = section(**args, **extra)
        assert row["cut_m2"] is None and "수직벽" in row["issues"][0]
