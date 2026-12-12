"""실제 도면을 쓰지 않고 직접 만든 DXF로 중심선 위치와 방향을 검산한다."""
from math import cos, inf, nan, pi, sin, sqrt, tan

import ezdxf
import pytest

from kpg.design_dxf import load_alignment


LAYER = {"layer": "CL 도로"}


@pytest.fixture
def drawing(tmp_path):
    doc = ezdxf.new("R2010")
    doc.layers.add(LAYER["layer"])
    model = doc.modelspace()
    path = tmp_path / "한글 경로 선형.DxF"

    def save():
        doc.saveas(path)
        return path

    return model, save


def check(p, x, y, te, tn):
    assert (p.e_m, p.n_m) == pytest.approx((x, y), abs=1e-7, rel=0)
    assert (p.tangent_e, p.tangent_n, p.right_e, p.right_n) == pytest.approx(
        (te, tn, tn, -te), abs=1e-9, rel=0)


@pytest.mark.parametrize("sign", [1, -1])
def test_bulge_large_xy_reverse_and_tangents(drawing, sign):
    m, save = drawing
    x, y = 1_234_567.12, 9_876_543.21
    m.add_line((10, 30), (0, 0))  # 다른 레이어
    m.add_text("방향", dxfattribs=LAYER)
    m.add_lwpolyline([(x-20, y, 0), (x, y, sign*tan(pi/8)),
                      (x+10, y+sign*10, 0), (x+10, y+sign*15, 0)], "xyb", dxfattribs=LAYER)
    path = save()
    raw = path.read_bytes()
    f = load_alignment(path, "cl 도로", 2.5)
    b = load_alignment(path, "CL 도로", 2.5, True)
    assert path.read_bytes() == raw
    assert f.start_sta_m == b.start_sta_m == 2.5
    assert f.end_sta_m == b.end_sta_m == pytest.approx(27.5+5*pi, abs=1e-11)
    assert not f.corner_stations and not b.corner_stations
    curve, = f.curves
    assert curve.ip_index == 1
    assert curve.bc_m == 22.5
    assert curve.ec_m == pytest.approx(22.5+5*pi)
    assert curve.direction == ("left" if sign > 0 else "right")
    assert curve.radius_m == pytest.approx(10)
    assert curve.angle_deg == pytest.approx(90)
    assert curve.tangent_length_m == pytest.approx(10)
    assert b.curves[0].bc_m == 7.5
    assert b.curves[0].direction != curve.direction
    check(f.at(2.5), x-20, y, 1, 0)
    check(f.at(22.5), x, y, 1, 0)
    check(f.at(curve.ec_m), x+10, y+sign*10, 0, sign)
    check(f.at(22.5+2.5*pi), x+5*sqrt(2), y+sign*(10-5*sqrt(2)), sqrt(.5), sign*sqrt(.5))
    check(f.at(f.end_sta_m), x+10, y+sign*15, 0, sign)
    for s in (2.5, 8, 22.5, 25, 30, f.end_sta_m):
        p = f.at(s)
        check(b.at(b.end_sta_m-(s-2.5)), p.e_m, p.n_m, -p.tangent_e, -p.tangent_n)


def test_arc_across_north_with_unordered_lines_and_anchor(drawing):
    m, save = drawing
    m.add_arc((0, 0), 10, 270, 0, dxfattribs=LAYER)
    m.add_line((10, 0), (10, 7), dxfattribs=LAYER)
    m.add_line((0, -10), (-5, -10), dxfattribs=LAYER)
    line = load_alignment(save(), "CL 도로", 0)
    check(line.at(0), -5, -10, 1, 0)
    check(line.at(5+pi*2.5), 5*sqrt(2), -5*sqrt(2), sqrt(.5), sqrt(.5))
    check(line.at(line.end_sta_m), 10, 7, 0, 1)
    assert line.end_sta_m == pytest.approx(12+pi*5, abs=1e-12)
    assert line.corner_stations == ()


@pytest.mark.parametrize("kind", ["ARC", "LWPOLYLINE"])
def test_major_arc_ocs_mirrored(drawing, kind):
    m, save = drawing
    options = LAYER | {"extrusion": (0, 0, -1)}
    if kind == "ARC":
        m.add_arc((0, 0), 10, 0, 270, dxfattribs=options)
    else:
        m.add_lwpolyline([(10, 0, tan(3*pi/8)), (0, -10, 0)], "xyb", dxfattribs=options)
    line = load_alignment(save(), "CL 도로", 0)
    assert line.end_sta_m == pytest.approx(15*pi, abs=1e-11)
    assert line.curves[0].direction == "right"
    assert line.curves[0].tangent_length_m is None
    check(line.at(0), -10, 0, 0, 1)
    check(line.at(pi*5), 0, 10, 1, 0)
    check(line.at(line.end_sta_m), 0, -10, -1, 0)


def test_corner_and_reverse_bisector(drawing):
    m, save = drawing
    m.add_line((0, 0), (8, 0), dxfattribs=LAYER)
    m.add_line((8, 3), (8, 0), dxfattribs=LAYER)
    path = save()
    f = load_alignment(path, "CL 도로", 10)
    b = load_alignment(path, "CL 도로", 10, reverse=True)
    assert f.corner_stations == (18.,) and b.corner_stations == (13.,)
    check(f.at(18), 8, 0, sqrt(.5), sqrt(.5))
    check(b.at(13), 8, 0, -sqrt(.5), -sqrt(.5))
    check(f.at(18.1), 8, .1, 0, 1)
    for invalid in (9, 22, nan, inf, "11", True):
        with pytest.raises(ValueError):
            f.at(invalid)


@pytest.mark.parametrize("lines,message", [
    ([(0, 0), (0, 0)], "중복"),
    ([(0, 0), (7, 0), (1, 0)], "되돌아"),
    ([(0, 0), (1, 0), (1, 1), (0, 0)], "고리"),
])
def test_invalid_polyline(drawing, lines, message):
    m, save = drawing
    m.add_lwpolyline(lines, dxfattribs=LAYER)
    with pytest.raises(ValueError, match=message):
        load_alignment(save(), "CL 도로", 0)


def test_branch_gap_or_detached_loop(drawing):
    m, save = drawing
    m.add_lwpolyline([(0, 0), (1, 0), (2, 0)], dxfattribs=LAYER)
    line = m.add_line((1, 0), (1, 1), dxfattribs=LAYER)
    with pytest.raises(ValueError, match="갈림길"):
        load_alignment(save(), "CL 도로", 0)
    line.dxf.start = (2.00001, 0)
    with pytest.raises(ValueError, match="끊겨"):
        load_alignment(save(), "CL 도로", 0)
    m.delete_entity(line)
    m.add_lwpolyline([(10, 0), (11, 0), (11, 1), (10, 0)], dxfattribs=LAYER)
    with pytest.raises(ValueError, match="고리"):
        load_alignment(save(), "CL 도로", 0)


@pytest.mark.parametrize("kind", ["closed", "inclined", "spline", "circle", "block", "full_arc"])
def test_reject_unsupported_geometry_in_selected_layer(drawing, kind):
    m, save = drawing
    m.add_line((0, 0), (10, 0), dxfattribs=LAYER)
    if kind == "closed":
        m.add_lwpolyline([(0, 0), (1, 0), (1, 1)], close=True, dxfattribs=LAYER)
    elif kind == "inclined":
        m.add_arc((0, 0), 10, 0, 90, dxfattribs=LAYER | {"extrusion": (0, 1, 1)})
    elif kind == "spline":
        m.add_spline([(10, 0), (11, 1), (13, 3)], dxfattribs=LAYER)
    elif kind == "circle":
        m.add_circle((0, 0), 10, dxfattribs=LAYER)
    elif kind == "block":
        m.doc.blocks.new("안쪽")
        m.add_blockref("안쪽", (1, 0), dxfattribs=LAYER)
    else:
        m.add_arc((0, 0), 10, 0, 360, dxfattribs=LAYER)
    with pytest.raises(ValueError):
        load_alignment(save(), "CL 도로", 0)


def test_invalid_file_layer_and_station(drawing):
    m, save = drawing
    m.add_line((0, 0), (5, 0), dxfattribs=LAYER)
    path = save()
    for layer, s, reverse in [(" ", 1, False), ("다른 레이어", 0, True), ("CL 도로", 0, 1),
                              *[("CL 도로", v, False) for v in (-1, True, "1", inf, nan, 1e20)]]:
        with pytest.raises(ValueError):
            load_alignment(path, layer, s, reverse)
    path.write_bytes(b"invalid dxf")
    with pytest.raises(ValueError, match="DXF"):
        load_alignment(path, "CL 도로", 0)
