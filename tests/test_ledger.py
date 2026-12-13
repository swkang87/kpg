"""토적표의 단위, 측점 연결과 소수 처리에 관한 합성 회귀 검사."""
from copy import deepcopy
from decimal import localcontext
from fractions import Fraction
from random import Random

import pytest

from designcore.ledger import MEASURES, calculate

pytestmark = pytest.mark.unit
POLICY = {"ground_state": "post_demo", "digits": 2, "rounding": "round"}


def section(station, cut=1, fill=0, **extra):
    return dict(alignment_id="본선", station_id=f"S{station}", station_m=station,
                cut_m2=cut, fill_m2=fill, source="합성 단면", **extra)


def test_units_and_separate_quantities():
    data = [section(-1, 3, 2, topsoil_m2=.1, removal_m2=1, clearing_m=3,
                    excavation_m2=.5, backfill_m2=.3, sand_m2=.1, ground_z_m=-4),
            section(3, 4, 1, topsoil_m2=.3, removal_m2=0, clearing_m=5,
                    excavation_m2=2, backfill_m2=1, sand_m2=.2, design_z_m=None)]
    before = deepcopy(data)
    out = calculate(data, POLICY)
    assert data == before
    assert out["issues"] == []
    assert out["rows"][0]["distance_m"] is None
    assert all(v is None for v in out["rows"][0]["amounts"].values())
    assert out["totals"] == out["display_totals"] == {
        "cut_m3": 14, "fill_m3": 6, "net_m3": 8, "topsoil_m3": .8,
        "removal_m3": 2, "clearing_m2": 16, "excavation_m3": 5,
        "backfill_m3": 2.6, "sand_m3": .6}
    assert MEASURES["clearing_m"] == "clearing_m2"
    assert "soil_m3" not in out["rows"][0]["amounts"]
    unknown = calculate(data, dict(POLICY, ground_state="unknown"))
    assert unknown["issues"] and unknown["totals"] == out["totals"]


def test_contiguous_alignments_zero_station_and_change_of_face():
    rows = [section(-4, 2), section(0, 4, face="before"), section(0, 7, face="after", distance_m=0),
            section(5, 1), dict(section(0, 0, 1), alignment_id="별도"),
            dict(section(7, 0, 3), alignment_id="별도")]
    out = calculate(rows, POLICY)
    assert not out["issues"]
    assert [r["distance_m"] for r in out["rows"]] == [None, 4, 0, 5, None, 7]
    assert [r["amounts"]["cut_m3"] for r in out["rows"]] == [None, 12, 0, 20, None, 0]
    assert out["totals"] == {"cut_m3": 32, "fill_m3": 14, "net_m3": 18}


def test_station_spacing_distinct_from_explicit_length():
    out = calculate([section(.1), section(.3), section(1, 3, distance_m=1.2)], POLICY)
    assert out["rows"][1]["distance_m"] == .2
    assert out["rows"][2]["distance_m"] == 1.2
    assert out["rows"][2]["issues"]
    assert "본선/S1" in out["issues"][0]
    assert out["totals"]["cut_m3"] == 2.6


def test_site_start_after_and_end_before_are_paired_per_block():
    site = [section(0, face="after"), section(4, face="before")]
    assert calculate(site, POLICY, kind="site")["totals"]["cut_m3"] == 4
    with pytest.raises(ValueError):
        calculate(site, POLICY)
    for i in range(2):
        broken = deepcopy(site)
        broken[i]["face"] = "single"
        with pytest.raises(ValueError):
            calculate(broken, POLICY, kind="site")


@pytest.mark.parametrize("rows", [
    [], [section(0)], [section(0), section(-1)], [section(0), section(0)],
    [section(0), section(1, face="before")], [section(0), section(1, face="after")],
    [section(0, face="before"), section(1, face="after")],
    [section(0, face="before"), section(0, face="after", distance_m=1)],
    [section(0), section(1, distance_m=0)], [section(0, distance_m=0), section(1)],
    [section(0), section(1, distance_m=-1)], [section(0), section(1, distance_m=None)],
    [section(0), dict(section(1), station_id="S0")],
    [section(0), section(1), dict(section(0), alignment_id="별도"),
     dict(section(1), alignment_id="별도"), section(2), section(3)],
])
def test_invalid_stations(rows):
    with pytest.raises(ValueError):
        calculate(rows, POLICY)


@pytest.mark.parametrize("mode,one,total", [("round", 2.68, 5.36), ("truncate", 2.67, 5.34),
                                           ("none", 2.675, 5.35)])
def test_decimal_interval_policy_before_sum(mode, one, total):
    with localcontext() as ctx:
        ctx.prec = 2
        out = calculate([section(i, 2.675) for i in range(3)], dict(POLICY, rounding=mode))
    assert out["rows"][1]["amounts"]["cut_m3"] == one
    assert out["totals"]["cut_m3"] == total
    assert out["display_totals"] == out["totals"]


def test_round_delivery_totals_then_compute_difference():
    data = [section(i, .025, .075) for i in range(3)]
    out = calculate(data, dict(POLICY, total_digits=1))
    assert out["totals"] == {"cut_m3": .06, "fill_m3": .16, "net_m3": -.1}
    assert out["display_totals"] == {"cut_m3": .1, "fill_m3": .2, "net_m3": -.1}
    out = calculate([section(0, .15, .14), section(1, .15, .14)], dict(POLICY, total_digits=1))
    assert out["totals"]["net_m3"] == .01
    assert out["display_totals"]["net_m3"] == .1


def test_unrounded_amounts_on_each_side_of_half():
    for value, expected in [(1.0049999999999997, 1), (1.005, 1.01), (1.0050000000000001, 1.01)]:
        out = calculate([section(0, value), section(1, value)], POLICY)
        assert out["totals"]["cut_m3"] == expected


def test_missing_stops_only_affected_quantities_and_is_not_zero():
    rows = [section(0, 0, 1, clearing_m=0), section(3, None, 1),
            section(5, 2, 1, clearing_m=2), section(10, 2, 1, clearing_m=0)]
    out = calculate(rows, dict(POLICY, total_digits=1))
    assert [r["amounts"]["cut_m3"] for r in out["rows"]] == [None, None, None, 10]
    assert "clearing_m" in out["rows"][1] and out["rows"][1]["clearing_m"] is None
    assert out["display_totals"] == out["totals"] == {
        "cut_m3": None, "net_m3": None, "clearing_m2": None, "fill_m3": 10}
    assert all("본선/S3" in message for message in out["issues"])
    assert out["issues"]


def test_parts_apply_as_a_group_missing_is_not_assumed():
    data = [section(0, soil_m2=1), section(3, soil_m2=1)]
    out = calculate(data, POLICY)
    assert out["issues"]
    assert out["totals"]["soil_m3"] == out["totals"]["cut_m3"] == 3
    assert out["totals"]["ripping_m3"] is None and out["totals"]["blasting_m3"] is None
    assert "subgrade_m3" not in out["totals"]


@pytest.mark.parametrize("total,parts", [
    ("cut_m2", {"soil_m2": .005, "ripping_m2": .005, "blasting_m2": 0}),
    ("fill_m2", {"subgrade_m2": .005, "embankment_m2": .005}),
    ("excavation_m2", {"excavation_soil_m2": .005, "excavation_ripping_m2": .005,
                       "excavation_blasting_m2": 0}),
])
def test_split_quantities_preserve_independent_rounding(total, parts):
    rows = [dict(section(i), **parts, **{total: .01}) for i in (0, 1)]
    for mode, parts_sum in [("round", .02), ("truncate", 0), ("none", .01)]:
        out = calculate(rows, dict(POLICY, rounding=mode))
        assert out["totals"][MEASURES[total]] == .01
        assert sum(out["totals"][MEASURES[k]] for k in parts) == parts_sum
        assert bool(out["issues"]) == (mode != "none")
    rows[0][total] = .03
    with pytest.raises(ValueError, match="분류"):
        calculate(rows, POLICY)


@pytest.mark.parametrize("change", [dict(ground_state="pre_demo"), dict(rounding="nearest"),
                                    dict(digits=True), dict(digits=-1), dict(digits=7),
                                    dict(total_digits=1.5), dict(total_digits=False),
                                    dict(another=""), dict(edition=1)])
def test_invalid_policy(change):
    with pytest.raises(ValueError):
        calculate([section(0), section(1)], dict(POLICY, **change))


@pytest.mark.parametrize("change", [dict(station_m=True), dict(cut_m2=-.01), dict(fill_m2="0"),
                                    dict(ground_z_m=float("nan")), dict(design_z_m=float("inf")),
                                    dict(clearing_m2=1), dict(source=""), dict(face=["after"]),
                                    dict(distance_m=1e280, sand_m2=1e100)])
def test_invalid_measurements(change):
    with pytest.raises(ValueError):
        calculate([section(0, sand_m2=1), dict(section(1), **change)], POLICY)


def test_reproduce_interval_sums_with_integer_arithmetic():
    random = Random(47)
    rows = [section(i/100, random.randrange(200)/100) for i in range(201)]
    for mode in ("round", "truncate", "none"):
        out = calculate(rows, dict(POLICY, rounding=mode))
        expected = Fraction()
        for left, right in zip(rows, rows[1:]):
            raw = (Fraction(str(left["cut_m2"])) + Fraction(str(right["cut_m2"]))) / 200
            if mode == "none":
                expected += raw
            else:
                digits = int(100*raw + (Fraction(1, 2) if mode == "round" else 0))
                expected += Fraction(digits, 100)
        assert out["totals"]["cut_m3"] == float(expected)


def test_partial_parts_cannot_exceed_full_area():
    with pytest.raises(ValueError, match="분류"):
        calculate([section(0, 1, soil_m2=2), section(2, 1, soil_m2=1)], POLICY)


def test_delivery_rounding_does_not_silently_reallocate():
    data = [section(i, .1, soil_m2=.05, ripping_m2=.05, blasting_m2=0) for i in range(2)]
    out = calculate(data, dict(POLICY, total_digits=1))
    assert out["totals"]["soil_m3"] == .05
    assert out["display_totals"]["soil_m3"] == out["display_totals"]["ripping_m3"] == .1
    assert out["display_totals"]["cut_m3"] == .1
    assert len(out["issues"]) == 1 and "표시 합계" in out["issues"][0]
