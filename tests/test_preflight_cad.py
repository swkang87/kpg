"""공개 시험용 임의 좌표로 DXF를 만들고 저장 후 다시 읽는다."""
import json
from math import pi

import ezdxf
import pytest

from kpg.preflight_cad import read_section


pytestmark = pytest.mark.unit
SCALE = {"scale_x": 1, "scale_y": 1}
BOX = [(0, 0), (6, 0), (6, 5), (0, 5)]


def _read(tmp_path, doc, boundary, label=None, **changes):
    spec = dict(SCALE, boundary_handle=boundary.dxf.handle.lower())
    if label is not None:
        spec["label_handle"] = label.dxf.handle
    spec.update(changes)
    path = tmp_path / "합성 단면.dxf"
    doc.saveas(path)
    before = path.read_bytes()
    result = read_section(path, spec)
    assert before == path.read_bytes()
    return json.loads(json.dumps(result, allow_nan=False))


def test_handles_absolute_location_and_scale(tmp_path):
    doc = ezdxf.new()
    model = doc.modelspace()
    pts = [(x + 1e7, y - 1e7) for x, y in BOX]
    entity = model.add_lwpolyline([pts[0], *pts, pts[0]], close=True)
    text = model.add_text("3.75 ㎡")
    result = _read(tmp_path, doc, entity, text, scale_x=.25, scale_y=.5)
    assert not result["issues"]
    assert result["area_m2"] == result["label_m2"] == 3.75
    assert result["boundary_handle"] == entity.dxf.handle
    assert result["label_handle"] == text.dxf.handle
    assert result["outlines"] == [[list(p) for p in pts + [pts[0]]]]


def test_layer_boxes_and_mtext_duplicate_candidates(tmp_path):
    doc = ezdxf.new()
    model = doc.modelspace()
    model.add_lwpolyline(BOX, close=True, dxfattribs={"layer": "경계"})
    model.add_lwpolyline([(x+8, y) for x, y in BOX], close=True, dxfattribs={"layer": "경계"})
    model.add_mtext(r"{\C2;1,200.50 m²}", dxfattribs={"layer": "주기", "insert": (15, 2)})
    model.add_text("999", dxfattribs={"layer": "주기", "insert": (0, 2)})
    path = tmp_path / "선택.dxf"
    doc.saveas(path)
    spec = dict(SCALE, boundary_layer="경계", bbox=[0, 0, 6, 5],
                label_layer="주기", label_bbox=[14, 0, 16, 3])
    read = read_section(path, spec)
    assert read["issues"] == []
    assert read["area_m2"] == 30 and read["label_m2"] == 1200.5
    read = read_section(path, dict(spec, bbox=[0, 0, 17, 6], label_bbox=[-1, 0, 17, 4]))
    assert read["area_m2"] is read["label_m2"] is None
    assert len(read["issues"]) == 2
    assert all("중복" in error for error in read["issues"])


@pytest.mark.parametrize("b", [1, -1])
def test_bulge_exact_circle_both_directions(tmp_path, b):
    doc = ezdxf.new()
    entity = doc.modelspace().add_lwpolyline([(0, 0, b), (4, 0, b)], format="xyb", close=True)
    result = _read(tmp_path, doc, entity, scale_x=.25, scale_y=2)
    assert result["area_m2"] == pytest.approx(2*pi, abs=1e-12)
    assert result["label_m2"] is None and result["issues"] == []
    assert len(result["outlines"][0]) > 20


@pytest.mark.parametrize("ccw", [True, False])
def test_hatch_straight_and_arc(tmp_path, ccw):
    doc = ezdxf.new()
    hatch = doc.modelspace().add_hatch()
    contour = hatch.paths.add_edge_path()
    contour.add_arc((0, 0), 3, 0, 180, ccw=ccw)
    contour.add_line((-3, 0) if ccw else (3, 0), (3, 0) if ccw else (-3, 0))
    result = _read(tmp_path, doc, hatch)
    assert not result["issues"]
    assert result["area_m2"] == pytest.approx(4.5*pi, abs=1e-12)
    assert max(y for _, y in result["outlines"][0]) == pytest.approx(3)


def test_hatch_nested_hole_and_island(tmp_path):
    doc = ezdxf.new()
    hatch = doc.modelspace().add_hatch()
    hatch.paths.add_polyline_path(BOX)
    hole = hatch.paths.add_edge_path(flags=0)
    hole.add_arc((3, 2.5), 2, 0, 360)
    hatch.paths.add_polyline_path([(2, 2), (3, 2), (3, 3), (2, 3)], flags=0)
    result = _read(tmp_path, doc, hatch)
    assert result["issues"] == []
    assert result["area_m2"] == pytest.approx(31-4*pi, abs=1e-12)
    assert len(result["outlines"]) == 3


@pytest.mark.parametrize("kind", ["ellipse", "open", "other_style", "cross", "gap"])
def test_hatch_uncertainty_holds_entire_area(tmp_path, kind):
    doc = ezdxf.new()
    hatch = doc.modelspace().add_hatch()
    hatch.paths.add_polyline_path(BOX)
    if kind == "ellipse":
        hatch.paths.add_edge_path().add_ellipse((3, 2), (1, 0), .5)
    elif kind == "open":
        hatch.paths.add_polyline_path(BOX, is_closed=False)
    elif kind == "other_style":
        hatch.dxf.hatch_style = 2
    elif kind == "cross":
        hatch.paths.add_polyline_path([(x+1, y+1) for x, y in BOX])
    else:
        boundary = hatch.paths.add_edge_path()
        boundary.add_line((1, 1), (2, 1))
        boundary.add_line((2, 2), (1, 1))
    result = _read(tmp_path, doc, hatch)
    assert result["area_m2"] is None and result["issues"] and not result["outlines"]


@pytest.mark.parametrize("bad", ["-", "12..34", "4.5 / 3", "1,25", "-3", "1.2m", "NaN"])
def test_bad_label_never_supplies_a_number(tmp_path, bad):
    doc = ezdxf.new()
    model = doc.modelspace()
    result = _read(tmp_path, doc, model.add_lwpolyline(BOX, close=True), model.add_text(bad))
    assert result["area_m2"] == 30
    assert result["label_m2"] is None and len(result["issues"]) == 1


@pytest.mark.parametrize("kind", ["open", "bow", "tilt", "missing", "width", "wrong_layer", "outside"])
def test_unusable_boundary(tmp_path, kind):
    doc = ezdxf.new()
    model = doc.modelspace()
    points = [BOX[j] for j in (0, 2, 1, 3)] if kind == "bow" else BOX
    poly = model.add_lwpolyline(points, close=kind != "open")
    if kind == "tilt":
        poly.dxf.extrusion = (0, 1, 1)
    if kind == "width":
        poly.dxf.const_width = .3
    options = {"missing": {"boundary_handle": "FFFFF"},
               "wrong_layer": {"boundary_layer": "다른층"},
               "outside": {"bbox": [0, 0, 2, 2]}}.get(kind, {})
    result = _read(tmp_path, doc, poly, model.add_text("0"), **options)
    assert result["area_m2"] is None and result["issues"]
    assert result["label_m2"] == 0


@pytest.mark.parametrize("bad", [{"scale_x": False}, {"scale_y": 0}, {"scale_x": -1},
                                 {"scale_x": float("inf")}, {"scale_y": "1"},
                                 {"bbox": [0, 0, 0, 5]}, {"bad": True}, {"boundary_handle": "xyz"}])
def test_spec_errors(tmp_path, bad):
    with pytest.raises(ValueError, match="계수|scale|bbox|설정|핸들"):
        read_section(tmp_path / "없음.dxf", {**SCALE, "boundary_handle": "AB", **bad})


def test_file_and_layout_errors(tmp_path):
    path = tmp_path / "다른 배치.dxf"
    spec = dict(SCALE, boundary_handle="AA")
    with pytest.raises(ValueError, match="DXF"):
        read_section(path, spec)
    ezdxf.new().saveas(path)
    with pytest.raises(ValueError, match="배치"):
        read_section(path, dict(spec, layout="없는배치"))


def test_polyline_hatch_signed_segment(tmp_path):
    doc = ezdxf.new()
    hatch = doc.modelspace().add_hatch()
    hatch.paths.add_polyline_path([(0, 0, 1), (6, 0), (6, 5), (0, 5)])
    result = _read(tmp_path, doc, hatch)
    assert result["area_m2"] == pytest.approx(30 + 4.5*pi, abs=1e-12)
    assert min(y for _, y in result["outlines"][0]) == pytest.approx(-3)


def test_tangent_hatch_rings_at_non_sampled_angle(tmp_path):
    from math import cos, radians, sin

    doc = ezdxf.new()
    hatch = doc.modelspace().add_hatch()
    angle = radians(24.25)
    for center in [(0, 0), (2*cos(angle), 2*sin(angle))]:
        hatch.paths.add_edge_path().add_arc(center, 1, 0, 360)
    result = _read(tmp_path, doc, hatch)
    assert result["area_m2"] is None and result["issues"]


def test_layout_with_right_aligned_label(tmp_path):
    from ezdxf.enums import TextEntityAlignment

    doc = ezdxf.new()
    layout = doc.layouts.new("단면 연습")
    boundary = layout.add_lwpolyline(BOX, close=True)
    label = layout.add_text("4.20").set_placement((9, 3), align=TextEntityAlignment.RIGHT)
    label.dxf.insert = (7, 3)
    result = _read(tmp_path, doc, boundary, label, layout=layout.name, label_bbox=[8, 2, 10, 4])
    assert result["label_m2"] == 4.2
    assert result["area_m2"] == 30
