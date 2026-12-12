"""합성 해석해로 폭별 비교와 조건시험이 섞이지 않는지 확인한다."""
from copy import deepcopy
import json

import pytest

from designcore.earthwork_compare import compare_interval, compare_section, effects, summarize


pytestmark = pytest.mark.unit


def section(left=-4, right=4, ground=102, lower=100):
    def line(value):
        return [[-8, value], [8, value]] if isinstance(value, (int, float)) else value
    return dict(bounds=[left, right], ground=line(ground), lower=line(lower))


def band(record, kind):
    return next(row for row in record["bands"] if row["kind"] == kind)


def test_15f_original_extra_ground_is_not_a_second_volume_component():
    original = section(right=8, ground=[[-4, 100], [4, 100], [4, 102], [8, 102]])
    kpg = section(ground=100)
    data = deepcopy([original, kpg])
    pair = compare_section(original, kpg)
    assert [original, kpg] == data
    result = compare_interval(pair, pair, 10)
    assert result["issues"] == []
    assert band(result, "common")["ground_m3"] == 0
    outside = band(result, "original_right")
    assert outside["ground_m3"] == outside["ground_alone_m3"] == -80
    assert outside["width_effect_m3"] == -80
    assert outside["ground_effect_m3"] == outside["lower_effect_m3"] == 0
    assert result["delta_m3"] == -80
    assert any("외측" in message and "경로" in message for message in result["warnings"])
    json.dumps(result, allow_nan=False)


def test_changing_left_and_right_only_once_and_no_extra_search_margin():
    original = section(-6, 2)
    kpg = section(-4, 5, ground=104, lower=101)
    pair = compare_section(original, kpg)
    assert len(pair["bands"]) == 5
    assert {row["kind"]: row["width_m"] for row in pair["bands"]} == {
        "common": 6, "original_left": 2, "original_right": 0, "kpg_left": 0, "kpg_right": 3}
    assert pair["original_m2"] == 16 and pair["kpg_m2"] == 27
    assert pair["ground_m2"] == 22 and pair["lower_m2"] == 11
    assert pair["delta_m2"] == 11
    assert pair["width_effect_m2"] == 2
    assert pair["lower_effect_m2"] == -9
    assert pair["ground_effect_m2"] == 18
    assert compare_interval(pair, pair, 0)["delta_m3"] == 0


def test_vertical_steps_and_grade_crossing_split_cut_and_fill():
    original = section(-2, 2, ground=[[-2, 99], [0, 101], [0, 104], [2, 98]])
    kpg = section(-2, 2, ground=100)
    cut = compare_section(original, kpg)
    fill = compare_section(original, kpg, work_item="fill")
    assert cut["original_m2"] == pytest.approx(.5 + 8/3)
    assert fill["original_m2"] == pytest.approx(.5 + 2/3)
    assert cut["ground_m2"] == fill["ground_m2"] == -2
    assert cut["delta_m2"] == pytest.approx(-cut["original_m2"])
    assert compare_interval(cut, compare_section(kpg, original), 12)["delta_m3"] == 0


def test_missing_outer_no_extrapolation_common_still_available():
    original = section(left=-7)
    kpg = section(lower=[[-4, 100], [4, 100]], ground=[[-4, 103], [4, 103]])
    pair = compare_section(original, kpg)
    assert pair["issues"] and pair["delta_m2"] is None
    assert pair["original_m2"] == 22 and pair["kpg_m2"] == 24
    assert band(pair, "original_left")["ground_m2"] is None
    assert band(pair, "original_left")["issue"]
    assert band(pair, "common")["delta_m2"] == 8
    interval = compare_interval(pair, compare_section(kpg, kpg), 8)
    assert interval["delta_m3"] is None and band(interval, "common")["delta_m3"] == 32


@pytest.mark.parametrize("gap", [None, [0, None]])
def test_gap_not_connected_even_for_zero_length(gap):
    pair = compare_section(section(ground=[[-4, 102], [-1, 102], gap, [1, 102], [4, 102]]), section())
    assert pair["issues"] and pair["original_m2"] is None
    assert compare_interval(pair, pair, 0)["delta_m3"] is None


def test_unconfirmed_limits_and_missing_lengths_are_not_zero():
    for original in (None, section() | {"bounds": None}, section(-7, -5)):
        section_result = compare_section(original, section())
        assert section_result["issues"] and section_result["delta_m2"] is None
    section_result = compare_section(section(), section())
    assert compare_interval(section_result, section_result, None)["delta_m3"] is None


def test_15c_cancellation_and_partial_unknown_totals():
    rows = [(0, 3), (4, 1)]
    result = summarize(rows)
    assert result["delta"] == 0 and result["absolute_sum"] == 6
    assert summarize([(0, 2)])["rate_pct"] is None
    partial = summarize(rows + [(None, 2)])
    assert partial["valid_rows"] == 2 and partial["missing_rows"] == 1
    assert partial["valid_delta"] == 0 and partial["valid_absolute_sum"] == 6
    assert partial["delta"] is partial["absolute_sum"] is None
    assert summarize([])["delta"] is None


def test_15d_fixed_two_orders_and_signed_residual():
    trials = {"단차 보존": 75, "철거 해제": 80}
    result = effects(90, 60, trials, 103, confirmed=75)
    assert result["individual"] == {"단차 보존": 15, "철거 해제": 20}
    assert result["interaction"] == 8 and result["combined_delta"] == 13
    assert result["confirmed_residual"] == -15 and result["baseline_delta"] == -30
    assert result["orders"] == [
        {"order": ["단차 보존", "철거 해제"], "contributions": {"단차 보존": 15, "철거 해제": 28}},
        {"order": ["철거 해제", "단차 보존"], "contributions": {"철거 해제": 20, "단차 보존": 23}}]
    assert result["ranges"] == {"단차 보존": [15, 23], "철거 해제": [20, 28]}
    assert result["raw_residual"] == result["display_gap"] == 0
    reverse = effects(90, 60, dict(reversed(trials.items())), 103)
    assert reverse["ranges"] == result["ranges"]
    assert reverse["interaction"] == 8
    assert reverse["confirmed_residual"] is None
    json.dumps(reverse, allow_nan=False)


def test_rounding_difference_does_not_change_source_and_no_permutation_search():
    result = effects(0, .005, {"가": .01, "나": .01, "다": .01}, .02, digits=2)
    assert result["baseline_rate_pct"] is None
    assert result["display_gap"] == -.02
    assert result["raw_residual"] == result["interaction"] == 0
    assert not result["orders"] and not result["ranges"]
    unknown = effects(20, 10, {"가": 12, "나": None}, 14)
    assert unknown["issues"] and unknown["interaction"] is unknown["raw_residual"] is None
    assert not unknown["orders"]


@pytest.mark.parametrize("bad", [float("nan"), True, -1, float("inf")])
def test_invalid_numbers_rejected(bad):
    with pytest.raises(ValueError):
        effects(100, bad, {"변경": 5}, 5)
    with pytest.raises(ValueError):
        summarize([(10, bad)])
    with pytest.raises(ValueError):
        compare_interval({}, {}, bad)


def test_15c_different_materials_and_excavation_items_do_not_combine():
    soil = section() | {"work_item": "cut", "material_class": "soil"}
    rock = section() | {"work_item": "cut", "material_class": "rock"}
    trench = section() | {"work_item": "trench", "material_class": "soil"}
    assert compare_section(soil, rock)["delta_m2"] is None
    assert compare_section(soil, trench)["delta_m2"] is None
    rejected = compare_interval(compare_section(soil, soil), compare_section(rock, rock), 5)
    assert rejected["issues"] and rejected["delta_m3"] is None


def test_wholly_right_and_crossing_ground_lower_changes():
    # 지반과 하부선을 각각 바꾸면 절토가 사라지지만 둘을 함께 바꿔도 음의 절토는 생기지 않는다.
    original = section(2, 7, ground=102, lower=101)
    kpg = section(3, 6, ground=100, lower=103)
    pair = compare_section(original, kpg)
    common = band(pair, "common")
    assert common["left_m"] == 3 and common["right_m"] == 6
    assert common["ground_alone_m2"] == -3 and common["ground_effect_m2"] == 0
    assert pair["width_effect_m2"] == -2 and pair["delta_m2"] == -5
    assert any("공통 폭" in message for message in pair["warnings"])


@pytest.mark.parametrize("bad", [
    {"bounds": [4, -4]}, {"lower": [[3, 0], [2, 5]]}, {"ground": [[0, 1], [0, 2], [0, 1], [1, 4]]},
    {"ground": [[0, float("nan")], [1, 1]]}, {"ground": [[0, 1], None, [-1, 1]]},
])
def test_reject_reversed_nonfinite_or_invalid_step(bad):
    with pytest.raises(ValueError):
        compare_section(section() | bad, section())


def test_three_conditions_only_total_interaction_and_missing_original():
    result = effects(None, 12, {"가": 7, "나": 8, "다": 13}, 6)
    assert result["issues"] and result["interaction"] == 2
    assert not result["orders"] and not result["ranges"]
    assert result["baseline_delta"] is None and result["combined_delta"] is None
    assert result["display_gap"] is None and result["confirmed_residual"] is None


def test_monotone_vertical_chain_keeps_both_one_sided_heights():
    original = section(ground=[[-4, 102], [0, 102], [0, 103], [0, 104], [4, 104]])
    result = compare_section(original, section())
    assert not result["issues"]
    assert result["original_m2"] == 24 and result["delta_m2"] == -8
