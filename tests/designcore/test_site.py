"""평행 단면의 평면 폭, 기울기, 사면, 수직 경계와 결측을 합성 정해로 확인한다."""
import json
import math

import pytest

from designcore.model import Point
from designcore.site import calculate


def block(name="B", start=2, end=8, low=-1, high=3, elevation=1, **kwargs):
    return dict(id=name, elevation_m=elevation,
                boundary=[[start, low], [end, low], [end, high], [start, high]]) | kwargs


def sections(*stations, z=3):
    return [dict(station_m=s, e_m=s, n_m=0, right_e=0, right_n=-1,
                 ground=[[-20, z], [20, z]]) for s in stations]


SLOPE = dict(cut_hv=1., fill_hv=1.5, max_width_m=4.)


def test_vertical_end_faces_have_no_extrapolated_quantity():
    lines = sections(0, 2, 3, 5, 8, 10)
    lines[0]["ground"] = lines[-1]["ground"] = []
    actual = calculate([block()], lines)
    rows = actual["rows"]
    assert [r["station_m"] for r in rows] == [2, 3, 5, 8]
    assert [r["face"] for r in rows] == ["after", "single", "single", "before"]
    assert [r["length_m"] for r in rows] == [None, 1, 2, 3]
    assert [r["cut_m3"] for r in rows] == [None, 8, 16, 24]
    assert [r["cumulative_cut_m3"] for r in rows] == [0, 8, 24, 48]
    assert all((r["left_m"], r["right_m"]) == (-3, 1) for r in rows)
    assert rows[-1]["design"] == [[-3, 1], [1, 1]]
    assert rows[-1]["ground"] == [[-3, 3], [1, 3]]
    assert actual["quantity_complete"]
    assert actual["summaries"] == [dict(block_id="B", area_m2=24, quantity_complete=True,
                                        cut_m3=48, fill_m3=0)]
    assert json.loads(json.dumps(actual, allow_nan=False)) == actual


def test_adjacent_blocks_end_and_start_at_same_station_without_smearing():
    a = block("A", end=5, elevation=1)
    b = block("B", start=5, elevation=5)
    c = block("C", low=3, high=6, elevation=2)
    result = calculate([a, b, c], sections(2, 5, 8))
    assert (result["cut_m3"], result["fill_m3"]) == (24 + 18, 24)
    assert [(r["face"], r["cut_m2"], r["fill_m2"]) for r in result["rows"][1:3]] == [
        ("before", 8, 0), ("after", 0, 8)]
    assert result["rows"][2]["cumulative_cut_m3"] == 0
    assert result["rows"][2]["length_m"] is None


def test_grades_use_first_vertex_and_right_is_not_north():
    b = block(low=2, high=6, grade_e_pct=5, grade_n_pct=-10)
    b["boundary"].append(b["boundary"][0])
    result = calculate([b], sections(2, 6, 8))
    assert result["rows"][0]["design"] == [[-6, .6], [-2, 1.]]
    assert result["rows"][-1]["design"] == [[-6, .9], [-2, 1.3]]
    assert result["cut_m3"] == pytest.approx(24 * (3 - .95))
    assert result["fill_m3"] == 0


def test_rotated_baseline_with_nonzero_station_and_large_world_coordinates():
    e0, n0 = 750000.25, 2100000.75

    def position(s, x):
        return [e0 + .6*s + .8*x, n0 + .8*s - .6*x]

    lines = [dict(station_m=s+12, e_m=position(s, 0)[0], n_m=position(s, 0)[1],
                  right_e=.8, right_n=-.6, ground=[[-5, 7], [5, 7]]) for s in (0, 2, 5, 10)]
    boundary = [position(s, x) for s, x in ((2, 1), (2, 3), (10, 3), (10, 1))]
    result = calculate([block(boundary=boundary, elevation=8)], lines)
    assert [r["station_m"] for r in result["rows"]] == [14, 17, 22]
    # 합성 경계를 실수로 회전시킬 때 원좌표가 이미 1 ulp 안에서 달라진다.
    for row in result["rows"]:
        assert (row["left_m"], row["right_m"]) == pytest.approx((1, 3), abs=math.ulp(n0))
        assert [z for x, z in row["design"]] == [8, 8]
    assert result["fill_m3"] == pytest.approx(16, abs=8*math.ulp(n0))


def test_touching_blocks_with_extra_vertex_on_shared_edge_in_rotated_coordinates():
    a = block("A", boundary=[[25, 0], [35, 0], [35, 5], [25, 5]])
    b = block("B", boundary=[[25, 0], [30, 0], [35, 0], [35, -5], [25, -5]])
    angle = .5493894671799431
    c, s = math.cos(angle), math.sin(angle)
    marks = {(e-30)*c+n*s+30 for item in (a, b) for e, n in item["boundary"]}
    data = [dict(station_m=t, e_m=30+c*(t-30), n_m=s*(t-30), right_e=s, right_n=-c,
                 ground=[[-20, 2], [20, 2]]) for t in sorted({0, 60, *marks})]
    assert calculate([a, b], data)["cut_m3"] == pytest.approx(100., abs=1.e-10)


def test_triangle_and_trapezoid_area_match_plan_area_without_adding_outside_stations():
    triangle = block(boundary=[[2, 3], [8, 3], [5, 7]])
    trapezoid = block("T", boundary=[[2, -3], [3, -6], [4, -6], [7, -3]])
    result = calculate([triangle, trapezoid], sections(0, 2, 3, 4, 5, 6, 7, 8, 10))
    assert result["rows"][0]["cut_m2"] == 0
    assert result["rows"][3]["cut_m2"] == 8
    assert result["rows"][6]["cut_m2"] == 0
    assert [r["area_m2"] for r in result["summaries"]] == [12, 9]
    assert result["cut_m3"] == 42


@pytest.mark.parametrize("elevation,cut,fill,limits", [
    (1, 72, 0, (-5, 3)), (5, 0, 84, (-6, 4)), (3, 0, 0, (-3, 1)),
])
def test_cut_fill_slope_triangles_or_zero_length_contact(elevation, cut, fill, limits):
    result = calculate([block(elevation=elevation, slope=SLOPE)], sections(2, 8))
    assert (result["cut_m3"], result["fill_m3"]) == (cut, fill)
    for row in result["rows"]:
        for i, x in zip((0, -1), limits):
            assert row["ground"][i] == row["design"][i] == [x, 3]


def test_first_hit_on_wall_including_fixed_width_and_interior_steps():
    lines = sections(2, 8)
    for s in lines:
        s["ground"] = tuple(Point(x, z) for x, z in (
            (-10, 5), (-4, 0), (-4, 3), (0, 3), (0, -1), (2, -1), (2, 2), (10, -4)))
    b = block(slope=SLOPE | {"fill_hv": 2})
    actual = calculate([b], lines)
    row = actual["rows"][0]
    assert row["design"] == [[-4, 2], [-3, 1], [1, 1], [2, .5]]
    assert row["ground"] == [[-4, 2], [-4, 3], [0, 3], [0, -1], [2, -1], [2, .5]]
    assert (row["cut_m2"], row["fill_m2"]) == (7.5, 3.75)
    assert (actual["cut_m3"], actual["fill_m3"]) == (45, 22.5)


def test_pointed_tip_still_has_two_slope_wings():
    b = block(boundary=[[2, 0], [8, 2], [8, -2]], slope=SLOPE)
    result = calculate([b], sections(2, 8))
    assert result["rows"][0]["design"] == [[-2, 3], [0, 1], [2, 3]]
    assert result["rows"][0]["cut_m2"] == 4
    assert result["cut_m3"] == 48


def test_missing_values_are_local_to_affected_blocks_and_never_bridged():
    lines = sections(2, 3, 4, 6, 8)
    lines[1]["ground"] = []
    result = calculate([block(), block("C", start=4, low=5, high=8)], lines)
    rows = result["rows"][:5]
    assert rows[1]["issue"] and rows[1]["cut_m2"] is None
    assert [r["cut_m3"] for r in rows] == [None, None, None, 16, 16]
    assert [r["cumulative_cut_m3"] for r in rows] == [0, None, None, None, None]
    assert result["summaries"][-1]["cut_m3"] == 24
    assert not result["quantity_complete"] and result["cut_m3"] is result["fill_m3"] is None


def test_no_hit_or_short_terrain_preserves_missing_quantities():
    data = sections(2, 8)
    data[0]["ground"] = [[-2, 3], [4, 3]]
    result = calculate([block(slope=SLOPE | {"max_width_m": 1.999})], data)
    first, last = result["rows"]
    assert "지반" in first["issue"] and "사면" in last["issue"]
    assert first["design"] == last["design"] == [[-3, 1], [1, 1]]
    assert not result["quantity_complete"]


@pytest.mark.parametrize("blocks", [
    [], None, [None], [{}], [block(), block()], [block("=BAD")], [block(" A")],
    [block(extra=True)], [block(grade_n_pct=math.nan)], [block(elevation=False)],
    [block(slope={})], [block(slope=SLOPE | {"cut_hv": 0})],
    [block(boundary=[])], [block(boundary=[[2, 0], [3, 0], [5, 0]])],
    [block(boundary=[[2, 1], [8, 0], [8, 1], [2, 0]])],
    [block(boundary=[[2, 0], [8, 0], [5, 1], [8, 2], [2, 2]])],
    [block(boundary=[[2, 0], [8, 0], [8, 0], [8, 2], [2, 2]])],
    [block(boundary=[[2, 0], [8, 0], [8, math.inf]])],
    [block(), block("B2")], [block(), block("B2", low=-2, high=0)],
    [block(slope=SLOPE), block("B2", low=4, high=7)],
    [block(slope=SLOPE), block("B2", low=6, high=7, slope=SLOPE)],
])
def test_invalid_and_overlapping_blocks(blocks):
    with pytest.raises(ValueError):
        calculate(blocks, sections(2, 3, 5, 8))


@pytest.mark.parametrize("lines", [
    [], sections(2), sections(8, 2), sections(2, 2, 8), sections(-1, 2, 8),
    sections(3, 5, 8), sections(2, 3, 5), [None, {}],
    *[[sections(2)[0], sections(8)[0] | values] for values in (
        dict(e_m=7), dict(n_m=1), dict(right_e=1), dict(right_n=1), dict(ground=None),
        dict(ground=[[3, 1], [2, 0]]), dict(ground=[[3, 1], [3, 1]]),
        dict(ground=[[1, 2], [3, 0], [3, 1], [3, 2]]), dict(ground=[[0, 0], [3, 1e999]]),
    )],
])
def test_invalid_cross_sections_or_incomplete_station_list(lines):
    with pytest.raises(ValueError):
        calculate([block()], lines)
