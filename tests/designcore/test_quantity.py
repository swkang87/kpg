"""독립 계산기의 수기 정답. 입력 정점 순서와 양단면평균법의 구간 경계를 고정한다."""
from dataclasses import replace
from fractions import Fraction
import math
import subprocess
import sys

import pytest

from designcore.geometry import profile
from designcore.model import Point, Section
from designcore.quantity import calculate


def line(*points):
    return tuple(Point(x, y, "야장", i+1, i) for i, (x, y) in enumerate(points, 1))


def sample(m, height=1., *, left=-5, right=5, face="single", alignment="A", station=None):
    return Section(alignment, station or f"S{m}", m, face, f"측점 {m}", line((left, height), (right, height)),
                   line((left, 0), (right, 0)))


def test_mixed_section_splits_at_intersection_even_in_existing_only():
    section = replace(sample(0, left=-2, right=2), ground=line((-2, 1), (2, -1)))
    first, = calculate([section], "existing_only").rows
    assert first.section is section
    assert (first.cut_m2, first.fill_m2) == (1., 1.)
    assert first.length_m is first.cut_m3 is first.fill_m3 is None
    assert first.cumulative_cut_m3 == first.cumulative_fill_m3 == 0.
    assert not first.issue
    shape, _ = profile(section)
    assert shape.pieces[0].right == shape.pieces[1].left == 0


def test_unequal_knots_crossings_and_exact_decimal_collinearity():
    # 0~1 m 높이차가 +1에서 -2, 1~2 m에서 -2에서 +1로 돌아온다.
    section = replace(sample(0), ground=line((-1, 51), (1, 51), (3, 51)),
                      design=line((0, 50), (1, 53), (1.5, 51.5), (2, 50)))
    shape, _ = profile(section)
    assert [p.right for p in shape.pieces] == [Fraction(1, 3), 1, Fraction(3, 2), Fraction(5, 3), 2]
    assert shape.cut == pytest.approx(1/3)
    assert shape.fill == pytest.approx(4/3)
    equal = replace(section, ground=line((0, 100.1), (.5, 100.2), (1, 100.3)),
                    design=line((0, 100.1), (1, 100.3)))
    row, = calculate([equal]).rows
    assert row.cut_m2 == row.fill_m2 == 0 and not row.issue


def test_vertical_edges_on_both_lines_and_at_limits_do_not_bridge_walls():
    ground = line((-10, 80), (-1, 80), (-1, 7), (0, 7), (0, 3), (1, 3), (1, -100), (10, -100))
    design = line((-1, 5), (0, 5), (0, 4), (1, 4))
    section = replace(sample(0), ground=ground, design=design)
    row, = calculate([section]).rows
    assert (row.cut_m2, row.fill_m2) == (2., 1.)
    assert row.section.ground == ground and row.section.design == design
    swapped = replace(section, ground=design, design=ground[2:-2])
    row, = calculate([swapped]).rows
    assert (row.cut_m2, row.fill_m2) == (1., 2.)


def test_before_after_keeps_two_areas_and_zero_volume_interval():
    sections = [sample(0, .2), sample(10, .2, face="before"), sample(10, .6, face="after"), sample(20, .6)]
    result = calculate(sections)
    assert [r.section for r in result.rows] == sections
    assert [r.cut_m2 for r in result.rows] == [2, 2, 6, 6]
    assert [r.length_m for r in result.rows] == [None, 10, 0, 10]
    assert [r.cut_m3 for r in result.rows] == [None, 20, 0, 60]
    assert [r.cumulative_cut_m3 for r in result.rows] == [0, 20, 20, 80]
    assert not result.suggestions
    # 전후 부호까지 바뀌어도 0 m 길이에서 전환 위치를 나눗셈으로 구하지 않는다.
    step = calculate([sample(0, face="before"), sample(0, -3, face="after")])
    assert not step.suggestions and step.rows[1].cut_m3 == step.rows[1].fill_m3 == 0


def test_close_boundaries_and_small_bumps_are_not_simplified():
    block = [sample(m, h, left=-7, right=8, face=face)
             for m, h, face in [(15, 0, "before"), (15, 1, "after"), (15.8, 1, "before"), (15.8, 0, "after")]]
    end = calculate(block).rows
    assert end[2].length_m == .8 and end[-1].cumulative_cut_m3 == 12.
    bump = [replace(sample(m, left=-25, right=25), ground=line((-25, 0), (0, .019), (25, 0))) for m in (0, 60)]
    first, last = calculate(bump).rows
    assert first.cut_m2 == .475 and last.cut_m3 == last.cumulative_cut_m3 == 28.5
    assert last.section.ground[1].elevation_m == .019


def test_suggestion_does_not_change_approved_rows_or_duplicate_actual_zero():
    sections = [sample(0), sample(20, -1)]
    old = calculate(sections, transition_mode="existing_only")
    proposed = calculate(sections)
    assert not old.suggestions and old.rows == proposed.rows
    assert old.rows[-1].cut_m3 == old.rows[-1].fill_m3 == 100.
    choice, = proposed.suggestions
    assert (choice.alignment_id, choice.start_id, choice.end_id) == ("A", "S0", "S20")
    assert choice.station_m == 10.
    assert choice.alternative_cut_m3 == choice.alternative_fill_m3 == 50.
    adopted = calculate([sections[0], sample(10, 0), sections[1]])
    assert not adopted.suggestions
    assert adopted.rows[-1].cumulative_cut_m3 == adopted.rows[-1].cumulative_fill_m3 == 50.


@pytest.mark.parametrize("sign", [-1, 1])
def test_nonuniform_but_proportional_depths_with_different_breaks(sign):
    # 두께가 2~6 m와 1~3 m다. 횡거리 전체가 길이의 2/3에서 동시에 바뀐다.
    start = replace(sample(11), ground=line((-5, 2*sign), (5, 6*sign)))
    end = replace(sample(41), ground=line((-5, -sign), (0, -2*sign), (5, -3*sign)))
    result = calculate((start, end))
    proposal, = result.suggestions
    assert proposal.station_m == 31
    actual = (proposal.alternative_cut_m3, proposal.alternative_fill_m3)
    assert actual == pytest.approx((400, 100) if sign > 0 else (100, 400))
    assert result.rows[-1].cut_m3+result.rows[-1].fill_m3 == 900


@pytest.mark.parametrize("end", [
    replace(sample(20), ground=line((-5, -1), (0, -2), (5, -1))),
    replace(sample(20), ground=line((-5, -1), (0, 0), (5, -1))),
    replace(sample(20), ground=line((-5, -1), (0, -1), (0, -2), (5, -2))),
    sample(20, -1, left=-4), sample(20, -1, left=-4, right=6),
    replace(sample(20), ground=line((-5, 1), (5, -1))),
])
def test_ambiguous_changes_are_notes_only(end):
    result = calculate([sample(0), end])
    note, = result.suggestions
    assert note.message and note.station_m is note.alternative_cut_m3 is note.alternative_fill_m3 is None
    assert not calculate([sample(0), end], "existing_only").suggestions


def test_mixed_areas_are_checked_locally_even_with_same_net_volume():
    a = replace(sample(0), ground=line((-5, 1), (5, -1)))
    b = replace(sample(10), ground=line((-5, -1), (5, 1)))
    note, = calculate([a, b]).suggestions
    assert note.station_m is None and "섞여" in note.message
    assert not calculate([a, replace(b, ground=a.ground)]).suggestions


@pytest.mark.parametrize("missing", [
    {"ground": ()}, {"design": ()}, {"ground": line((-4.999, 1), (5, 1))},
    {"ground": line((-6, 1), (4.999, 1))},
])
def test_unavailable_section_preserves_lengths_without_partial_total_or_extrapolation(missing):
    bad = replace(sample(10, face="before"), **missing)
    later = sample(0, 0, alignment="B")
    result = calculate([sample(0), bad, sample(10, face="after"), sample(15), later])
    start, empty, after, valid, reset = result.rows
    assert empty.issue and empty.cut_m2 is empty.fill_m2 is None
    assert empty.length_m == 10 and after.length_m == 0
    assert empty.cut_m3 is after.cut_m3 is after.fill_m3 is None
    assert not after.issue and after.cut_m2 == valid.cut_m2 == 10
    assert valid.cut_m3 == 50 and valid.fill_m3 == 0
    assert all(r.cumulative_cut_m3 is r.cumulative_fill_m3 is None for r in (empty, after, valid))
    assert start.cumulative_cut_m3 == reset.cumulative_cut_m3 == 0 and reset.length_m is None
    assert not result.suggestions
    first, = calculate([replace(bad, face="single")]).rows
    assert first.cumulative_cut_m3 is first.cumulative_fill_m3 is None


@pytest.mark.parametrize("bad", [
    line((0, 0)), line((0, 1), (0, 2)), line((0, 0), (1, 1), (1, 1)),
    line((0, 0), (1, 1), (1, 2), (1, 3)), line((0, 4), (-1, 7)),
    line((0, False), (1, 1)), line((0, 4), (math.inf, 1)), line((0, math.nan), (1, 0)),
    (Point(0, 0, point_seq=1), Point(1, 2, source_row=9, point_seq=1)),
    (Point(0, 0), Point(1, 2), Point(2, 3, point_seq=1)),
])
def test_bad_lines_are_errors_even_without_a_design(bad):
    with pytest.raises(ValueError, match="A/S0/single"):
        calculate([replace(sample(0), ground=bad, design=())])


@pytest.mark.parametrize("bad", [
    [], [sample(0), sample(0)], [sample(2), sample(1)], [sample(-1)], [sample(math.nan)],
    [sample(0, face="before")], [sample(0, face="after")], [sample(0, face="invalid")],
    [sample(0, face="before"), sample(1, face="after")],
    [sample(0, face="before"), sample(0, face="after", station="다른점")],
    [sample(1), sample(2, station="S1")], [sample(1), sample(1, alignment="B"), sample(2)],
    [sample(0), sample(1, alignment="")], [replace(sample(0), station_id=" ")],
])
def test_invalid_order_and_keys_raise(bad):
    with pytest.raises(ValueError):
        calculate(bad)


def test_invalid_mode_and_numeric_overflow():
    with pytest.raises(ValueError, match="정책"):
        calculate([sample(0)], "guess")
    with pytest.raises(ValueError, match="범위"):
        calculate([sample(0, 1e308)])
    with pytest.raises(ValueError, match="범위"):
        calculate([sample(0, 1e100), sample(1e300)])


def test_tiny_positive_areas_and_volumes_are_not_reported_as_zero():
    with pytest.raises(ValueError, match="단면적"):
        calculate([sample(0, 1e-200, left=0, right=1e-200)])
    with pytest.raises(ValueError, match="구간 물량"):
        calculate([sample(0, 1e-200), sample(1e-200, 0)])
    result = calculate([sample(0, 1e307, face="before"), sample(0, 1e307, face="after")])
    assert result.rows[-1].cut_m3 == 0 and not result.suggestions


def test_independent_without_site_packages():
    subprocess.run([sys.executable, "-S", "-c", """
import sys
from designcore.quantity import calculate
from designcore.model import Point, Section
pts = (Point(0, 1), Point(3, 1))
row, = calculate([Section('A', 'S', 0, 'single', 'S', pts, pts)]).rows
assert row.cut_m2 == 0
assert not any(name.split('.')[0] in ('kpg', 'PySide6') for name in sys.modules)
"""], check=True)
