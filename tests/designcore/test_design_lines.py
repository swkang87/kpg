"""합성 DXF를 써서 지형선 교점, 보간 전 결측과 중복·충돌 처리를 확인한다."""
from dataclasses import replace
import math

import ezdxf
import pytest

from designcore.alignment import build_alignment
from designcore.model import Point
from kpg.design_lines import LineTerrain


LAYER = {"layer": "지형 선_A"}
NORTH = build_alignment([dict(e_m=0, n_m=-2), dict(e_m=0, n_m=2)]).at(2)


@pytest.fixture
def drawing(tmp_path):
    doc = ezdxf.new("R2010", units=ezdxf.units.M)
    doc.layers.add(LAYER["layer"])
    path = tmp_path / "지형선 시험.dxf"

    def read(gap=5., layer="지형 선_a"):
        doc.saveas(path)
        before = path.read_bytes()
        terrain = LineTerrain(path, layer, gap)
        assert path.read_bytes() == before
        return terrain

    return doc.modelspace(), read


def expected(*pairs):
    return tuple(Point(x, z, "__lines__", 0, i) for i, (x, z) in enumerate(pairs, 1))


def lines(m, offsets):
    for x in offsets:
        m.add_line((x, -1, 10+x), (x, 2, 10+x), dxfattribs=LAYER)


def test_clipped_width_interpolated_center_and_layer_isolation(drawing):
    m, read = drawing
    # x=-4, z=8에서 x=4, z=12까지의 평면에 x=1, z=11인 꺾임 하나.
    m.add_line((0, -1, 10), (2, 1, 12), dxfattribs=LAYER)
    m.add_line((4, -3, 9), (4, 1, 13), dxfattribs=LAYER)
    m.add_polyline3d([(-5, -3, 7), (-3, 3, 9)], dxfattribs=LAYER)
    m.add_line((0, -1, 99), (0, 1, 99))  # 다른 레이어
    m.doc.layout().add_line((0, -1, 99), (0, 1, 99), dxfattribs=LAYER)
    m.add_text("지형", dxfattribs=LAYER)
    m.add_point((0, 0, 99), dxfattribs=LAYER)
    terrain = read()
    assert terrain.section(NORTH, 2, 2.5) == expected((-2, 9.2), (0, 10.4), (1, 11), (2.5, 11.5))
    assert terrain.section(replace(NORTH, n_m=4), 1, 1) == ()


def test_reversed_duplicates_shared_vertices_closed_and_repeated_points(drawing):
    m, read = drawing
    square = [(-2, 1, 4), (2, 1, 6), (2, -1, 8), (-2, -1, 2)]
    m.add_polyline3d(square, close=True, dxfattribs=LAYER)
    m.add_line(square[2], square[1], dxfattribs=LAYER)
    lines(m, [0, 0])
    m.add_polyline3d([(0, -1, 9), (0, 0, 10), (0, 0, 10), (0, 1, 11)], dxfattribs=LAYER)
    assert read(2).section(NORTH, 2, 2) == expected((-2, 3), (0, 10), (2, 7))


def test_arc_right_positive_and_interpolated_z_on_georeferenced_lines(drawing):
    m, read = drawing
    line = build_alignment([dict(e_m=300000, n_m=500000),
                            dict(e_m=300030, n_m=500000, radius_m=15),
                            dict(e_m=300030, n_m=500050)])
    p = line.at(15 + 15 * math.pi / 4)
    # 진행은 북동, 오른쪽은 남동. 측점 중심은 (300015,500015)에서 남동으로 15m.
    for x in (-3, -1, 1, 3):
        def xyz(d):
            return (300015+(15+x+d)/math.sqrt(2), 500015+(-15-x+d)/math.sqrt(2), 100+x+d)
        m.add_line(xyz(-1), xyz(3), dxfattribs=LAYER)
    result = read(2).section(p, 3, 2)
    assert [v.offset_m for v in result] == pytest.approx([-3, -1, 0, 1, 2], abs=1e-8)
    assert [v.elevation_m for v in result] == pytest.approx([97, 99, 100, 101, 102], abs=1e-8)


@pytest.mark.parametrize("offsets", [
    [-1.9, 0, 2], [-2, 0, 1.9], [0], [-2, 2], [-3, -.5, 1, 2], [-2, 0, 1, 3.1],
])
def test_missing_coverage_or_too_wide_gap_before_clipping_or_center(drawing, offsets):
    m, read = drawing
    lines(m, offsets)
    assert read(2).section(NORTH, 2, 2) == ()


def test_unneeded_outside_lines_do_not_invalidate_section(drawing):
    m, read = drawing
    lines(m, [-4, -2, 0, 2, 4])
    m.add_line((-4, -1, 30), (-4, 1, 30), dxfattribs=LAYER)
    m.add_line((3, 0, 10), (4, 0, 10), dxfattribs=LAYER)
    assert read(2).section(NORTH, 2, 2) == expected((-2, 8), (0, 10), (2, 12))


@pytest.mark.parametrize("offset", [-2., 0., 2.])
def test_height_conflict_including_required_outside_support(drawing, offset):
    m, read = drawing
    lines(m, [-2, 0, 2])
    m.add_line((offset, -1, 5), (offset, 1, 5), dxfattribs=LAYER)
    with pytest.raises(ValueError, match="표고가 충돌"):
        read().section(NORTH, 1.5, 1.5)


@pytest.mark.parametrize("x0,x1", [(-.5, 1), (.5, .5), (1.5, 1.6)])
def test_cross_section_overlap_and_vertical_are_not_interpreted_as_steps(drawing, x0, x1):
    m, read = drawing
    lines(m, [-2, 0, 2])
    m.add_line((x0, 0, 5), (x1, 0, 6), dxfattribs=LAYER)
    with pytest.raises(ValueError, match="겹치거나 수직"):
        read().section(NORTH, 1, 1)


def test_needs_layer_and_actual_elevations(drawing):
    m, read = drawing
    m.add_line((0, 0), (0, 1), dxfattribs=LAYER)
    with pytest.raises(ValueError, match="레이어"):
        read(layer=" ")
    with pytest.raises(ValueError, match="유효한 지형선"):
        read(layer="다른 층")
    with pytest.raises(ValueError, match="모든 표고가 0"):
        read()
    m.add_lwpolyline([(1, 0), (1, 1)], dxfattribs=LAYER)
    with pytest.raises(ValueError, match="3D POLYLINE"):
        read()


@pytest.mark.parametrize("value", [0, -1, True, "3", math.nan, math.inf])
def test_gap_and_width_must_be_finite_positive(drawing, value):
    m, read = drawing
    lines(m, [-1, 1])
    with pytest.raises(ValueError, match="최대 간격"):
        read(value)
    terrain = read()
    with pytest.raises(ValueError, match="좌측 폭"):
        terrain.section(NORTH, value, 1)
    with pytest.raises(ValueError, match="우측 폭"):
        terrain.section(NORTH, 1, value)


def test_profile_rejects_nonfinite_and_degenerate_geometry(drawing):
    m, read = drawing
    m.add_line((0, 0, 4), (0, 0, 4), dxfattribs=LAYER)
    with pytest.raises(ValueError, match="유효한 지형선"):
        read()
    m.add_line((1, 1, 4), (2, 2, math.nan), dxfattribs=LAYER)
    with pytest.raises(ValueError, match="유한|DXF"):
        read()


def test_broken_file_and_invalid_orientation(tmp_path, drawing):
    file = tmp_path / "깨진 도면.dxf"
    file.write_bytes(b"invalid dxf")
    with pytest.raises(ValueError, match="DXF"):
        LineTerrain(file, "지형", 1)
    m, read = drawing
    lines(m, [-1, 1])
    terrain = read()
    with pytest.raises(ValueError, match="법선"):
        terrain.section(replace(NORTH, right_e=-1), 1, 1)
    with pytest.raises(ValueError, match="정밀도"):
        terrain.section(replace(NORTH, e_m=500000.), 1.e-20, 1)


def test_zero_elevation_is_valid_among_nonzero_vertices(drawing):
    m, read = drawing
    lines(m, [-1, 1])
    m.add_polyline3d([(0, -1, 1024), (0, 0, .1), (0, 1, 12)], dxfattribs=LAYER)
    m.add_line((.1, -1), (.1, 1), dxfattribs=LAYER)
    assert read().section(NORTH, 1, 1) == expected((-1, 9), (0, .1), (.1, 0), (1, 11))


def test_surface_plane_repeated_sections_with_different_bearings(drawing):
    m, read = drawing
    # 단일 평면 z = 4 + 2*x - y. 촘촘한 남북 지형선은 측선 양끝에서 잘린다.
    for i in range(-200, 201):
        x = i/10
        m.add_line((x, -8, 12+2*x), (x, 8, -4+2*x), dxfattribs=LAYER)
    terrain = read(.3)
    for bearing in (-1., -.4, .5, .9, 2., 3.):
        line = build_alignment([dict(e_m=0, n_m=0),
                                dict(e_m=10*math.sin(bearing), n_m=10*math.cos(bearing))])
        for station in (0., 2., 4.):
            p = line.at(station)
            profile = terrain.section(p, 2, 3)
            assert profile[0].offset_m == -2 and profile[-1].offset_m == 3
            assert len({v.offset_m for v in profile}) == len(profile) > 4
            assert any(v.offset_m == 0 for v in profile)
            for point in profile:
                x = p.e_m + point.offset_m*p.right_e
                y = p.n_m + point.offset_m*p.right_n
                assert point.elevation_m == pytest.approx(4+2*x-y, abs=1.e-10, rel=0)
