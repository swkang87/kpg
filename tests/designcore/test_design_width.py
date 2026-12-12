"""합성 포장 경계만으로 측선의 좌우 폭, 확폭, 판정 불가 지점을 확인한다."""
from dataclasses import replace
from math import cos, inf, nan, pi, sin, sqrt, tan

import ezdxf
import pytest

from designcore.alignment import Position, build_alignment
from kpg.design_width import WidthBoundary


PAVE = {"layer": "PAVE 포장"}
NORTH = Position(123.125, 0, 0, 0, 1, 1, 0)


@pytest.fixture
def drawing(tmp_path):
    doc = ezdxf.new("R2010")
    doc.layers.add(PAVE["layer"])
    path = tmp_path / "한글 계획 평면.DxF"

    def save():
        doc.saveas(path)
        return path

    return doc.modelspace(), save


def boundary(save, limit=15):
    return WidthBoundary(save(), "pave 포장", limit)


def test_widening_exact_width_including_shared_endpoints_and_reversed_direction(drawing):
    m, save = drawing
    m.add_line((-3, 0), (-3, 5), dxfattribs=PAVE)
    m.add_line((-5, 10), (-3, 5), dxfattribs=PAVE)
    m.add_lwpolyline([(2, 0), (2, 5), (4, 10)], dxfattribs=PAVE)
    m.add_text("표준", dxfattribs=PAVE)
    m.add_point((0, 0), dxfattribs=PAVE)
    m.add_line((-1, 0), (-1, 10))  # 선택하지 않은 레이어
    m.add_line((5.01, 0), (5.01, 10), dxfattribs=PAVE)  # 검색 한계 밖
    path = save()
    raw = path.read_bytes()
    line = build_alignment([dict(e_m=0, n_m=0), dict(e_m=0, n_m=10)])
    widths = WidthBoundary(path, "Pave 포장", 5)
    assert widths.widths(line.at(0)) == (3, 2)
    assert widths.widths(line.at(5)) == (3, 2)
    assert widths.widths(line.at(7.5)) == (4, 3)
    assert widths.widths(line.at(10)) == (5, 4)
    assert widths.widths(Position(0, 0, 10, 0, -1, -1, 0)) == (4, 5)
    assert path.read_bytes() == raw


def test_modelspace_legacy_polyline_z_ignored_and_negative_ocs(drawing):
    m, save = drawing
    m.add_polyline3d([(-4, -8, 90), (-6, 8, 150)], dxfattribs=PAVE)
    pl = m.add_polyline2d([(-3, -4), (-3, 4)], dxfattribs={**PAVE, "extrusion": (0, 0, -1)})
    pl.vertices[0].dxf.bulge = -1
    assert boundary(save).widths(NORTH) == pytest.approx((5, 7))


@pytest.mark.parametrize("kind", ["LWPOLYLINE", "POLYLINE"])
def test_closed_boundary_uses_last_segment_and_refuses_collinear_endcap(drawing, kind):
    m, save = drawing
    points = [(-3, -5), (4, -5), (4, 5), (-3, 5)]
    add = m.add_lwpolyline if kind == "LWPOLYLINE" else m.add_polyline2d
    add(points, close=True, dxfattribs=PAVE)
    w = boundary(save)
    assert w.widths(NORTH) == (3, 4)
    with pytest.raises(ValueError, match="123.125.*공선"):
        w.widths(replace(NORTH, n_m=-5))


@pytest.mark.parametrize("sign", [1, -1])
def test_arc_across_zero_and_semicircle_bulge_are_not_chords(drawing, sign):
    m, save = drawing
    opt = dict(**PAVE, extrusion=(0, 0, sign))
    m.add_arc((sign*2, 0), 4, 270 if sign > 0 else 90, 90 if sign > 0 else 270, dxfattribs=opt)
    m.add_lwpolyline([(-sign, -3, -sign), (-sign, 3, 0)], "xyb", dxfattribs=opt)
    q = replace(NORTH, n_m=1.2345)
    assert boundary(save).widths(q) == pytest.approx(
        (1+sqrt(9-q.n_m**2), 2+sqrt(16-q.n_m**2)), abs=1e-11, rel=0)


def test_large_xy_rotated_section_cuts_concentric_edges(drawing):
    m, save = drawing
    center = (3_100_000.12, 7_600_000.34)
    for r in (16, 25):
        m.add_arc(center, r, 15, 78, dxfattribs=PAVE)
    a = .687
    q = Position(42, center[0]+20*cos(a), center[1]+20*sin(a), -sin(a), cos(a), cos(a), sin(a))
    assert boundary(save).widths(q) == pytest.approx((4, 5), abs=1e-8, rel=0)


def test_major_arc_can_cross_both_sides_and_nearly_straight_bulge_is_resolved(drawing):
    m, save = drawing
    m.add_lwpolyline([(0, -5, tan(3*pi/8)), (-5, 0, 0)], "xyb", dxfattribs=PAVE)
    assert boundary(save).widths(replace(NORTH, n_m=3)) == pytest.approx((4, 4))
    m.delete_all_entities()
    m.add_line((-3, -10), (-3, 10), dxfattribs=PAVE)
    m.add_lwpolyline([(4, -10, 1e-8), (4, 10, 0)], "xyb", dxfattribs=PAVE)
    assert boundary(save).widths(NORTH) == pytest.approx((3, 4+1e-7), abs=1e-12, rel=0)


def test_circle_edge_tangent_and_two_roots_on_one_side_rejected(drawing):
    m, save = drawing
    m.add_line((-2, -10), (-2, 10), dxfattribs=PAVE)
    m.add_arc((5, 0), 3, 0, 180, dxfattribs=PAVE)
    w = boundary(save)
    with pytest.raises(ValueError, match="123.125.*접합니다"):
        w.widths(replace(NORTH, n_m=3))
    with pytest.raises(ValueError, match="123.125.*우측.*여러"):
        w.widths(replace(NORTH, n_m=1))


@pytest.mark.parametrize("lines, error", [
    ([], "우측.*없습니다"),
    ([((16, -2), (16, 2))], "우측.*없습니다"),
    ([((0, -2), (0, 2))], "중심"),
    ([((2, 0), (4, 0))], "공선"),
    ([((3, -2), (3, 2)), ((4, 2), (4, -2))], "우측.*여러"),
    ([((4, -2), (4, 2)), ((4, 2), (4, -2))], "우측.*중복"),
    ([((3, 1), (4, 0)), ((4, 0), (5, 1))], "우측.*접촉"),
])
def test_station_identified_for_ambiguous_width(drawing, lines, error):
    m, save = drawing
    m.add_line((-3, -2), (-3, 2), dxfattribs=PAVE)
    for a, b in lines:
        m.add_line(a, b, dxfattribs=PAVE)
    with pytest.raises(ValueError, match="측점 123.125 m.*"+error):
        boundary(save).widths(NORTH)


@pytest.mark.parametrize("limit", [0, -1, True, nan, inf, "3"])
def test_bad_width_limit(drawing, limit):
    _, save = drawing
    with pytest.raises(ValueError, match="양수"):
        boundary(save, limit)


def test_invalid_layer_geometry_or_file(drawing, tmp_path):
    m, save = drawing
    with pytest.raises(ValueError, match="모형 공간"):
        boundary(save)
    with pytest.raises(ValueError, match="레이어"):
        WidthBoundary(save(), " ", 1)
    with pytest.raises(ValueError, match="일반 DXF"):
        WidthBoundary(tmp_path / "누락.dxf", "PAVE", 1)
    m.add_circle((0, 0), 1, dxfattribs=PAVE)
    with pytest.raises(ValueError, match="CIRCLE"):
        boundary(save)
    m.delete_all_entities()
    m.add_lwpolyline([(0, 0), (2, 4)], dxfattribs={**PAVE, "extrusion": (0, 1, 0)})
    with pytest.raises(ValueError, match="기울어진"):
        boundary(save)


def test_joining_line_and_arc_once_or_grazing_only(drawing):
    m, save = drawing
    m.add_line((-3, -5), (-3, 5), dxfattribs=PAVE)
    m.add_arc((0, 0), 4, 270, 0, dxfattribs=PAVE)
    extension = m.add_line((4, 9), (4, 0), dxfattribs=PAVE)
    # 같은 원의 연장부에서만 생기는 교점과 반대쪽 접점은 포함하지 않는다.
    m.add_arc((3, 0), 2, 10, 160, dxfattribs=PAVE)
    m.add_arc((2, 1), 1, 0, 90, dxfattribs=PAVE)
    assert boundary(save).widths(NORTH) == pytest.approx((3, 4))
    extension.dxf.start = (4, -9)
    with pytest.raises(ValueError, match="123.125.*우측.*접촉"):
        boundary(save).widths(NORTH)


def test_position_normal_must_match_tangent_and_be_finite(drawing):
    m, save = drawing
    m.add_line((-1, -1), (-1, 1), dxfattribs=PAVE)
    m.add_line((1, -1), (1, 1), dxfattribs=PAVE)
    w = boundary(save)
    for q in (replace(NORTH, right_e=-1), replace(NORTH, e_m=nan), replace(NORTH, right_n=2)):
        with pytest.raises(ValueError, match="123.125.*단위법선"):
            w.widths(q)


def test_design_road_uses_actual_axis_widths_but_labelled_lengths(drawing, tmp_path):
    import json
    from kpg.design_road import run

    m, save = drawing
    m.add_line((0, 0), (0, 10), dxfattribs={"layer": "CL"})
    for x in (-6, 6):
        m.add_line((x, 0, 11), (x, 10, 11), dxfattribs={"layer": "G"})
    m.add_line((-2, 0), (-4, 10), dxfattribs=PAVE)
    m.add_line((3, 0), (3, 10), dxfattribs=PAVE)
    path = save()
    side = dict(width_m=1, slope_pct=0)
    spec = dict(schema_version="KPG-road/1", name="합성 확폭", revision="R01", alignment_id="C",
                length_unit="m", horizontal_crs="합성 평면", vertical_datum="합성 표고",
                alignment=dict(path=path.name, layer="CL", start_sta_m=0, station_interval_m=5),
                terrain=dict(path=path.name, kind="lines", layer="G", max_gap_m=13),
                pavement_boundary=dict(path=path.name, layer=PAVE["layer"], max_width_m=5),
                profile=[dict(station_m=s, elevation_m=10.5) for s in (0, 10)],
                templates={"T": dict(left=dict(side, extension_m=.5), right=side, pavement_m=.5)},
                template="T", stations=[0, 5, 10], axis_stations_m=[0, 6, 10])
    project = tmp_path / "확폭.json"
    project.write_text(json.dumps(spec), encoding="utf-8")
    _, record = run(project, tmp_path)
    rows = record["sections"]
    assert [r["left_width_m"] for r in rows] == pytest.approx([2, 3.2, 4])
    assert [r["right_width_m"] for r in rows] == [3, 3, 3]
    assert [r["cut_m2"] for r in rows] == pytest.approx([5.5, 6.7, 7.5])
    assert record["summaries"][0]["cut_m3"] == pytest.approx(66)
    assert record["source_sha256"]["pavement_boundary"] == record["source_sha256"]["alignment"]
