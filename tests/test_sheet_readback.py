"""합성 단면의 전후 식별, 비대칭 축척, CAD 개별 수정과 검산 보류."""
from copy import deepcopy
import json

import ezdxf
import pytest

from kpg.sheet_readback import audit


pytestmark = pytest.mark.unit


@pytest.fixture
def drawing():
    # 같은 측점의 직전·직후를 각각 다른 도곽에 둔다. 가로 1:200, 세로 1:50.
    doc = ezdxf.new("R2010", units=ezdxf.units.MM)
    doc.appids.add("KPG_XS")
    layers = {}
    for name in ("ground", "stripped", "design", "surface", "cut", "fill"):
        doc.layers.add("XS_" + name)
        layers[name] = {"name": "XS_" + name}
    manifest = dict(id="ab" * 16, format="KPG-section-sheets/1", pages=2, sections=[],
                    template=dict(scale_x=200, scale_y=50, layers=layers))

    def add(role, xy):
        points = [(x0 + x, 80 + y) for x, y in xy]
        obj = doc.modelspace().add_lwpolyline(
            points, close=role in ("cut", "fill"), dxfattribs={"layer": layers[role]["name"]})
        obj.set_xdata("KPG_XS", [(1000, value) for value in (manifest["id"], row["id"], role)])
        row["entities"].setdefault(role, []).append(obj.dxf.handle)
        row["vertices"][obj.dxf.handle] = points
        return obj

    for n, face in enumerate(("before", "after"), 1):
        x0 = 100 + (n - 1) * 450
        row = dict(id=f"S{n:04d}", sheet=n, label="20 m " + face, station_m=20, face=face,
                   origin=[x0, 80], datum_m=32., bbox=[x0 - 35, 50, x0 + 35, 150],
                   cut_m2=6., fill_m2=0., issue="", entities={}, vertices={})
        manifest["sections"].append(row)
        add("ground", [(-15, 24), (15, 24)])
        add("stripped", [(-15, 20), (15, 20)])
        add("design", [(-15, 0), (15, 0)])
        add("cut", [(-15, 0), (15, 0), (15, 20), (-15, 20)])
    return doc, manifest


def _object(drawing, role):
    doc, manifest = drawing
    return doc.entitydb[manifest["sections"][1]["entities"][role][0]]


def _run(drawing, tmp_path):
    doc, manifest = drawing
    before = deepcopy(manifest)
    path = tmp_path / "수정 도면.dxf"
    doc.saveas(path)
    original = path.read_bytes()
    report = audit(manifest, path)
    assert original == path.read_bytes() and before == manifest
    return json.loads(json.dumps(report, allow_nan=False))


def _after(drawing, tmp_path, status):
    result = _run(drawing, tmp_path)
    assert result["status"] == "review" and result["issues"]
    first, second = result["rows"]
    assert first["status"] == "same" and first["cut_m2"] == 6
    assert second["status"] == status and second["issue"]
    return second


def test_nonuniform_scale_and_stripped_ground(drawing, tmp_path):
    result = _run(drawing, tmp_path)
    assert result["status"] == "calculated" and not result["issues"]
    for row in result["rows"]:
        assert row["status"] == "same" and not row["changed_roles"]
        assert row["cut_m2"] == row["boundary_cut_m2"] == 6
        assert row["fill_m2"] == row["boundary_fill_m2"] == 0


def test_single_face_design_edit_does_not_reuse_closed_boundary(drawing, tmp_path):
    # 토공선이 제거 후 지반선을 가로지르면 절토·성토 삼각형 각 1.5 ㎡.
    _object(drawing, "design").set_points([(535, 80), (565, 120)])
    row = _after(drawing, tmp_path, "changed")
    assert row["changed_roles"] == ["design"]
    assert row["cut_m2"] == row["fill_m2"] == 1.5
    assert row["delta_cut_m2"] == -4.5 and row["delta_fill_m2"] == 1.5
    assert row["boundary_cut_m2"] == 6 and row["boundary_fill_m2"] == 0
    assert "불일치" in row["issue"]


def test_boundary_edit_alone(drawing, tmp_path):
    _object(drawing, "cut").set_points([(535, 80), (565, 80), (565, 100), (535, 90)])
    row = _after(drawing, tmp_path, "changed")
    assert row["changed_roles"] == ["cut"] and row["delta_cut_m2"] == 0
    assert row["boundary_cut_m2"] == 4.5
    assert "폐합" in row["issue"]


def test_moved_same_area_and_raw_ground_edit(drawing, tmp_path):
    _object(drawing, "cut").translate(1, 0, 0)
    _object(drawing, "ground").translate(0, 1, 0)
    row = _after(drawing, tmp_path, "changed")
    assert row["changed_roles"] == ["ground", "cut"] and row["delta_cut_m2"] == 0
    assert "제거 후 지반선" in row["issue"]


def test_site_vertical_step_with_no_removal(drawing, tmp_path):
    doc, manifest = drawing
    ref = manifest["sections"][1]
    obj = _object(drawing, "stripped")
    del ref["vertices"][obj.dxf.handle], ref["entities"]["stripped"]
    doc.modelspace().delete_entity(obj)
    _object(drawing, "ground").set_points([(535, 80), (550, 80), (550, 100), (565, 100)])
    row = _after(drawing, tmp_path, "changed")
    assert row["cut_m2"] == 3 and row["delta_cut_m2"] == -3


@pytest.mark.parametrize("edit", ["missing", "untagged", "copy", "extra", "wrong_tag", "layer", "outside",
                                  "arc", "width", "elevation", "plane", "incomplete", "reversed", "closed",
                                  "open_polygon", "crossing", "source_issue"])
def test_ambiguous_or_unusable_geometry_is_held(drawing, tmp_path, edit):
    doc, manifest = drawing
    obj = _object(drawing, "design")
    if edit == "missing":
        doc.modelspace().delete_entity(obj)
    elif edit == "untagged":
        obj.discard_xdata("KPG_XS")
    elif edit == "copy":
        doc.modelspace().add_entity(obj.copy())
    elif edit == "extra":
        doc.modelspace().add_line((535, 80), (565, 80), dxfattribs={"layer": "XS_design"})
    elif edit == "wrong_tag":
        obj.set_xdata("KPG_XS", [(1000, v) for v in (manifest["id"], "S0001", "design")])
    elif edit == "layer":
        obj.dxf.layer = "0"
    elif edit == "outside":
        obj.translate(0, -100, 0)
    elif edit == "arc":
        obj.set_points([(535, 80, 1), (565, 80, 0)], format="xyb")
    elif edit == "width":
        obj.dxf.const_width = 1
    elif edit == "elevation":
        obj.dxf.elevation = 1
    elif edit == "plane":
        obj.dxf.extrusion = (0, 0, -1)
    elif edit == "incomplete":
        obj.set_points([(534, 80), (565, 80)])
    elif edit == "reversed":
        obj.set_points([(565, 80), (535, 80)])
    elif edit == "closed":
        obj.closed = True
    elif edit == "open_polygon":
        _object(drawing, "cut").closed = False
    elif edit == "crossing":
        _object(drawing, "cut").set_points([(535, 80), (565, 100), (565, 80), (535, 100)])
    else:
        manifest["sections"][1].update(issue="사면 미교차", cut_m2=None, fill_m2=None)
    row = _after(drawing, tmp_path, "hold")
    assert row["cut_m2"] is row["fill_m2"] is row["delta_cut_m2"] is row["delta_fill_m2"] is None


def test_drawing_must_be_from_same_export_in_mm(drawing, tmp_path):
    doc, manifest = drawing
    doc.units = ezdxf.units.M
    with pytest.raises(ValueError, match="단위"):
        _run(drawing, tmp_path)
    doc.units = ezdxf.units.MM
    manifest["id"] = "cd" * 16
    with pytest.raises(ValueError, match="식별"):
        _run(drawing, tmp_path)


def test_reference_handles_are_unique(drawing, tmp_path):
    manifest = drawing[1]
    manifest["sections"][0]["entities"]["cut"] *= 2
    with pytest.raises(ValueError, match="핸들"):
        _run(drawing, tmp_path)


def test_bad_file(drawing, tmp_path):
    path = tmp_path / "잘못된 파일.dxf"
    path.write_bytes(b"not a drawing")
    with pytest.raises(ValueError, match="DXF"):
        audit(drawing[1], path)


@pytest.mark.parametrize("edit", ["changed", "removed", "converted"])
def test_only_tracked_text_checked_without_substituting_area(drawing, tmp_path, edit):
    doc, manifest = drawing
    target = manifest["sections"][1]
    obj = doc.modelspace().add_text("절토 6.000 ㎡")
    handle = obj.dxf.handle
    target["texts"] = {handle: obj.dxf.text}
    doc.modelspace().add_text("메모")
    assert _run(drawing, tmp_path)["status"] == "calculated"
    if edit == "changed":
        obj.dxf.text = "절토 10.000 ㎡"
    elif edit == "removed":
        doc.modelspace().delete_entity(obj)
    else:
        # 같은 핸들에 다른 종류의 객체가 있을 때도 해당 문자가 확인된 것으로 보지 않는다.
        obj = doc.modelspace().add_mtext("절토 6.000 ㎡")
        handle = obj.dxf.handle
        target["texts"] = {handle: obj.text}
    row = _after(drawing, tmp_path, "changed")
    assert row["cut_m2"] == row["boundary_cut_m2"] == 6
    assert row["changed_text_handles"] == [handle] and row["changed_roles"] == ["text"]
    assert "측점 또는 수량 문자 변경" in row["issue"]


def test_display_uses_both_scales_and_preserves_steps(drawing, tmp_path):
    doc, manifest = drawing
    design = _object(drawing, "design")
    design.set_points([(535, 80), (540, 80), (540, 79.6), (565, 80)])
    path = tmp_path/"단차.dxf"
    doc.saveas(path)
    profiles = {}
    report = audit(manifest, path, profiles=profiles)
    assert report == audit(manifest, path)
    assert report["rows"][1]["status"] == "changed"
    assert [t.role for t in profiles["S0002"]] == ["design", "stripped"]
    a, b = profiles["S0002"]
    assert a.original == ((-3., 32.), (3., 32.))
    assert a.edited[1] == (-2., 32.)
    assert a.edited[2] == pytest.approx((-2., 31.98))
    assert b.edited == ((-3., 33.), (3., 33.))
    assert not profiles["S0001"][0].changed


def test_display_never_reuses_unidentified_line(drawing, tmp_path):
    doc, manifest = drawing
    _object(drawing, "design").discard_xdata("KPG_XS")
    path = tmp_path/"사본.dxf"
    doc.saveas(path)
    profiles = {}
    assert audit(manifest, path, profiles=profiles)["rows"][1]["status"] == "hold"
    assert list(profiles) == ["S0001"]


def test_changed_boundary_is_closed_for_display(drawing, tmp_path):
    doc, manifest = drawing
    _object(drawing, "cut")[1] = (564, 80)
    path = tmp_path/"경계.dxf"
    doc.saveas(path)
    profiles = {}
    result = audit(manifest, path, profiles=profiles)
    t = profiles["S0002"][0]
    assert t.role == "cut" and t.original[0] == t.original[-1] and t.edited[0] == t.edited[-1]
    assert "불일치" in result["rows"][1]["issue"]


@pytest.mark.parametrize("scale_y, drop", [(100, .2), (50, .4)])
def test_same_ground_distance_under_different_paper_scales(drawing, tmp_path, scale_y, drop):
    from kpg.sheet_compare import first_offset, read_at
    doc, manifest = drawing
    manifest["template"].update(scale_x=100, scale_y=scale_y)
    entity = _object(drawing, "design")
    row = manifest["sections"][1]
    path = tmp_path/"축척.dxf"
    fixed = [(540., 80.), (550., 80.), (552.875, 80.)]
    row["vertices"][entity.dxf.handle] = fixed
    row["cut_m2"] = 1.2875 * scale_y * .020
    entity.set_points([fixed[0], (550., 80.-drop), fixed[2]])
    doc.saveas(path)
    profiles = {}
    report = audit(manifest, path, profiles=profiles)
    t = profiles["S0002"][0]
    assert read_at(t, first_offset(t)).delta == pytest.approx(-.02)
    assert report["rows"][1]["delta_cut_m2"] == pytest.approx(.012875)
