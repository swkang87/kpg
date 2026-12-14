"""도면 대조 좌표를 읽을 때 빈 폭이나 수직벽을 추정으로 채우지 않는다."""
import pytest

from kpg.sheet_compare import Trace, first_offset, neighbours, offsets, read_at

pytestmark = pytest.mark.unit


def line(a, b):
    return Trace("design", "토공선", tuple(a), tuple(b), True)


def test_added_point_is_compared_at_its_own_offset():
    t = line([(-2, 0), (2, 4)], [(-2, 0), (1, 1), (2, 4)])
    assert offsets(t) == [-2, 1, 2]
    assert first_offset(t) == 1
    assert read_at(t, 1).delta == -2
    assert read_at(t, -.5).delta == -1
    assert read_at(t, -2).delta == 0
    assert read_at(t, 2.1).delta is None


def test_removed_vertex_and_detail_ends():
    t = line([(0, 10), (1, 12), (2, 16), (3, 12), (4, 10)],
             [(0, 10), (1, 12), (3, 12), (4, 10)])
    assert first_offset(t) == 2
    assert read_at(t, 2).delta == -4
    assert {x for x, _ in t.window()} == {1, 2, 3}


@pytest.mark.parametrize("line_b", [
    [(-1, 2), (0, 4), (0, 1), (1, 1)],
    [(0, 4), (1, 4), (1, 1), (-1, 1), (-1, 4), (0, 4)],
])
def test_multiple_levels_are_not_averaged(line_b):
    r = read_at(line([(-1, 2), (1, 2)], line_b), 0)
    assert r.original == (2.,) and r.edited == (1., 4.)
    assert r.delta is None and "복수" in r.difference()


def test_no_extrapolation_or_alignment_by_nearest():
    t = line([(-1, 10), (1, 10)], [(0, 20), (1, 20)])
    r = read_at(t, -.000001)
    assert r.original == (10.,) and r.edited == ()
    assert r.delta is None and "범위 밖" in r.difference()
    assert read_at(t, 0).delta == 10


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_nonfinite_offset(value):
    with pytest.raises(ValueError, match="횡거리"):
        read_at(line([], []), value)


def test_links_reuse_quantity_blocks_and_recorded_edges():
    rows = [dict(id=i, block_id=b, length_m=l) for i, b, l in
            (("01", "A", None), ("02", "B", None), ("03", "A", 0),
             ("04", "A", None), ("05", "B", 10), ("06", "A", 5))]
    assert neighbours(rows) == {"03": "01", "05": "02", "06": "04"}
