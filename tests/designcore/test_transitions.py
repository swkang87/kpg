"""명시 채택은 원래 단면과 원본 행을 유지하고 합성 단면만 새로 끼워 넣는다."""
from dataclasses import replace

import pytest

from designcore.model import Point, Section
from designcore.quantity import calculate
from designcore.transitions import apply_transitions


def _line(*coords):
    return tuple(Point(x, z, "야장", i+1, i) for i, (x, z) in enumerate(coords, 1))


def _section(m, depth, face="single", route="A"):
    return Section(route, f"S{m}", m, face, f"측점 {m}", _line((-5, 100+depth), (5, 100+depth)),
                   _line((-5, 100), (5, 100)))


def _request(a=0, b=20, route="A"):
    return dict(alignment_id=route, start_id=f"S{a}", end_id=f"S{b}")


def test_explicit_choice_keeps_original_measurements_and_marks_synthetic_points():
    source = (_section(0, 1), _section(20, -1))
    assert apply_transitions(source, []) == source
    accepted = [_request()]
    result = apply_transitions(source, accepted)
    first, zero, last = result
    assert first is source[0] and last is source[1] and accepted == [_request()]
    assert zero.alignment_id == "A" and zero.station_m == 10 and zero.face == "single"
    assert "전환" in zero.station_label and zero.station_id not in ("S0", "S20")
    assert zero.ground == zero.design == (Point(-5, 100, "__transition__", 0, 1),
                                          Point(5, 100, "__transition__", 0, 2))
    actual = calculate(result)
    assert not actual.suggestions
    assert actual.rows[1].cut_m2 == actual.rows[1].fill_m2 == 0
    assert actual.rows[2].cumulative_cut_m3 == actual.rows[2].cumulative_fill_m3 == 50
    original = calculate(source).rows[-1]
    assert original.cut_m3 == original.fill_m3 == 100
    with pytest.raises(ValueError, match="후보"):
        apply_transitions(result, accepted)


def test_interpolate_union_of_knots_inside_design_only():
    # 유효 폭 -2~2 m. 양 끝의 두께는 0이고 +1 m 횡거리에서 +3 m와 -6 m다.
    # 더 넓은 지반에 있는 폭 바깥 단차는 계산에 영향을 주지 않는다.
    start = replace(_section(10, 1),
                    ground=_line((-4, 3), (-4, 6), (0, 14), (.5, 14), (1, 14), (3, 6)),
                    design=_line((-2, 10), (0, 12), (2, 10)))
    end = replace(_section(40, -1),
                  ground=_line((-3, 22), (-1, 18), (1, 18), (1.5, 22), (4, 42)),
                  design=_line((-2, 20), (-1, 20), (2, 26)))
    result = apply_transitions((start, end), [_request(10, 40)])
    zero = result[1]
    assert zero.station_m == 20 and zero.design == zero.ground
    assert [p.offset_m for p in zero.design] == [-2, -1, 0, .5, 1, 1.5, 2]
    assert [p.elevation_m for p in zero.design] == [40/3, 14] + [46/3]*5
    assert [p.point_seq for p in zero.design] == list(range(1, 8))
    # 삼각형 면적 6, 12에 구간 길이 10, 20을 각각 곱하고 반으로 나눈다.
    row = calculate(result).rows[-1]
    assert (row.cumulative_cut_m3, row.cumulative_fill_m3) == (30, 120)


def test_height_uses_exact_depth_ratio_not_rounded_station():
    a = replace(_section(1000000, 1), ground=_line((-5, -1), (5, -1)), design=_line((-5, -2), (5, -2)))
    b = replace(_section(1000001, -2), ground=_line((-5, 2), (5, 2)), design=_line((-5, 4), (5, 4)))
    zero = apply_transitions((a, b), [_request(1000000, 1000001)])[1]
    assert zero.station_m == 1000000 + 1/3
    assert all(p.elevation_m == 0 for p in zero.ground + zero.design)


def test_transition_height_below_supported_range_is_not_changed_to_zero():
    a = replace(_section(0, 1), ground=_line((-5, 5e-324), (5, 5e-324)), design=_line((-5, -2), (5, -2)))
    b = replace(_section(20, -1), ground=_line((-5, 0), (5, 0)), design=_line((-5, 1), (5, 1)))
    with pytest.raises(ValueError, match="표고"):
        apply_transitions((a, b), [_request()])


def test_multiple_alignments_keep_zero_length_pair_and_independent_order():
    source = (_section(0, 1), _section(10, -1, "before"), _section(10, 3, "after"),
              _section(20, -1), _section(0, -3, route="B"), _section(10, 1, route="B"))
    requests = [_request(0, 10, "B"), _request(10, 20), _request(0, 10)]
    original = apply_transitions(source, requests)
    assert original == apply_transitions(source, requests[::-1])
    assert [s.station_m for s in original] == [0, 5, 10, 10, 17.5, 20, 0, 7.5, 10]
    assert original[2:4] == source[1:3]
    assert len({original[i].station_id for i in (1, 4, 7)}) == 3
    row = calculate(original).rows[3]
    assert row.length_m == row.cut_m3 == row.fill_m3 == 0
    partial = apply_transitions(source, requests[:1])
    assert partial[:-2] == source[:-1] and partial[-2] == original[-2]
    assert len(calculate(partial).suggestions) == 2
    with pytest.raises(ValueError, match="후보"):
        apply_transitions(source, [_request(10, 10)])
    with pytest.raises(ValueError, match="후보"):
        apply_transitions(source, [_request(0, 20)])


def test_generated_id_collision_does_not_replace_an_existing_station():
    source = (_section(0, 1), _section(20, -1))
    existing = apply_transitions(source, [_request()])[1].station_id
    source += (replace(_section(30, -1), station_id=existing),)
    result = apply_transitions(source, [_request()])
    assert result[-1].station_id == existing and len({s.station_id for s in result}) == 4
    assert result == apply_transitions(source, [_request()])


@pytest.mark.parametrize("invalid", [
    None, _request(), [_request(), _request()], [None], [True], [{}],
    [{"alignment_id": "A", "start_id": "S0"}], [_request() | {"station_m": 12}],
    [_request() | {"alignment_id": " A"}], [_request() | {"end_id": []}],
    [_request(), _request(route="B")], [_request(20, 0)],
])
def test_invalid_requests_rejected_together(invalid):
    with pytest.raises(ValueError, match="전환"):
        apply_transitions((_section(0, 1), _section(20, -1)), invalid)


@pytest.mark.parametrize("change", [
    dict(design=()),
    dict(design=_line((-4, 100), (5, 100))),
    dict(ground=_line((-5, 99), (0, 99), (0, 98), (5, 98))),
    dict(ground=_line((-5, 99), (0, 98), (5, 99))),
    dict(ground=_line((-5, 99), (5, 101))),
    dict(ground=_line((-5, 100), (5, 100))),
    dict(ground=_line((-5, 101), (5, 101))),
])
def test_notes_gaps_zero_or_no_change_are_not_selectable(change):
    source = (_section(0, 1), replace(_section(20, -1), **change))
    with pytest.raises(ValueError, match="전환"):
        apply_transitions(source, [_request()])
