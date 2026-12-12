"""합성 되메우기 단면 및 관 실연장 대조."""
from math import pi, sqrt

import pytest

from designcore.pipe_deduction import calculate

pytestmark = pytest.mark.unit


def rect(x=0, y=0, w=6, h=4):
    return {"outer": [[x, y], [x+w, y], [x+w, y+h], [x, y+h]]}


def pipe(x, key="P"):
    return dict(id=key, kind="pipe", center=[x, 2], outer_diameter_m=2)


def project(*objects, boundary=None):
    rows = [dict(station_m=s, source="합성 단면", objects=list(objects),
                 boundary=[rect()] if boundary is None else boundary) for s in (0, 8)]
    return dict(method="section", evidence="연습 조건", sections=rows)


def length():
    return dict(method="length", evidence="연습 조건", gross_m3=100, ledger_m3=90,
                pipes=[dict(id="P", source="합성 관", outer_diameter_m=1, inner_diameter_m=.8,
                            actual_length_m=11, excluded_length_m=3)],
                extras=[dict(id="A", source="별도 기초", kind="foundation", volume_m3=2)])


def test_two_inside_and_clipping():
    out = calculate(project(pipe(1.2), pipe(4, "Q")))
    assert out["issues"] == []
    assert out["sections"][0]["overlap_m2"] == 0
    assert out["deduction_m3"] == 16*pi
    for x, fraction in [(0, .5), (-2, 0)]:
        out = calculate(project(pipe(x)))
        assert abs(out["deduction_m3"] - 8*pi*fraction) <= out["error_bound_m3"] < 1e-5


def test_holes_union_and_boundary():
    boundary = dict(rect(), holes=[rect(1, 1, 1, 1)["outer"]])
    a = dict(rect(-1, 0, 4, 2), kind="foundation", id="F")
    b = dict(rect(2, 0, 2, 2), kind="sand", id="S")
    out = calculate(project(a, b, boundary=[boundary, boundary]))
    row = out["sections"][0]
    assert row["by_kind_area_m2"] == {"foundation": 8, "sand": 4}
    assert row["by_kind_m2"] == {"foundation": 5, "sand": 4}
    assert row["overlap_m2"] == 2
    assert (row["gross_m2"], row["deduction_m2"], out["net_m3"]) == (23, 7, 128)


def test_intersection_circles_and_arc():
    out = calculate(project(pipe(2), pipe(3, "Q")))
    exact = 8*(2*pi-(2*pi/3 - sqrt(3)/2))
    assert abs(out["deduction_m3"] - exact) <= out["error_bound_m3"] < 1e-5
    for b in (-1, 1):
        out = calculate(project(boundary=[dict(outer=[[0, 1, b], [2, 1, b]])]))
        assert out["net_m3"] == pytest.approx(8*pi, abs=1e-12)


def test_before_after_zero_length():
    data = project()
    first, last = data["sections"]
    data["sections"] = [first, dict(first, station_m=5, face="before"),
                        dict(last, station_m=5, face="after", boundary=[]), dict(last, boundary=[])]
    out = calculate(data)
    assert out["net_m3"] == 120
    assert out["sections"][0]["gross_m3"] is None
    assert out["sections"][2]["distance_m"] == out["sections"][2]["gross_m3"] == 0
    data["sections"][1]["face"] = "single"
    assert calculate(data)["net_m3"] is None


def test_actual_length_and_separate_alternatives():
    data = length()
    out = calculate(data)
    assert out["pipes"][0]["effective_length_m"] == 8
    assert out["deduction_m3"] == 2*pi + 2
    assert out["diff_m3"] == pytest.approx(8-2*pi)
    del data["gross_m3"]
    data["sections"] = project(pipe(2))["sections"]
    for mode, deduction in [("section", 8*pi), ("length", 2*pi+2)]:
        out = calculate(dict(data, method=mode))
        assert out["deduction_m3"] == deduction
        assert out["section_net_m3"] == 192-8*pi
        assert out["length_net_m3"] == 192-(2*pi+2)
    for changes in [dict(evidence=""), dict(method=None), dict(method=["section", "length"])]:
        out = calculate(dict(data, **changes))
        assert out["issues"] and out["net_m3"] is None
        assert out["section_net_m3"] is not None and out["length_net_m3"] is not None


@pytest.mark.parametrize("changes", [dict(outer_diameter_m=None), dict(inner_diameter_m=2),
                                     dict(excluded_length_m=-1), dict(excluded_length_m=12),
                                     dict(excluded_length_m=None), dict(id="A"), dict(source="")])
def test_invalid_pipe(changes):
    data = length()
    data["pipes"][0].update(changes)
    out = calculate(data)
    assert out["net_m3"] is None and out["issues"]


def test_missing_and_negative():
    for data in [project(pipe(1), pipe(3)), project(boundary=[dict(outer=[[1, 1], [2, 2]])]),
                 dict(length(), gross_m3=1), dict(length(), ledger_m3=-1)]:
        out = calculate(data)
        assert out["net_m3"] is None and out["issues"]
    data = project(pipe(2))
    del data["sections"][1]["objects"]
    assert calculate(data)["net_m3"] is None


def test_touching_surfaces_and_missing_objects():
    a = dict(rect(0, 0, 1, 1), kind="sand", id="S")
    b = dict(rect(1, 0, 1, 1), kind="foundation", id="F")
    data = project(a, b, pipe(4))
    out = calculate(data)
    assert out["deduction_m3"] == 8*(pi+2)
    for row in data["sections"]:
        del row["objects"]
    out = calculate(data)
    assert out["gross_m3"] == 192
    assert out["sections"][0]["deduction_m2"] is None
    assert out["issues"] and out["net_m3"] is None
