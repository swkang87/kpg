"""현황도 위 도로 계획. 현장 자료 없이 치수와 구간별 간섭을 독립 검산한다."""
import csv
import json
from math import pi, tan

import ezdxf
import pytest
from PIL import Image

from kpg.__main__ import main
from kpg.design_document import Document
from kpg.plan_base import BaseMap
from kpg.plan_layout import widths
from kpg.plan_review import review
from kpg.plan_sample import sample, sample_section
from kpg.plan_task import publish, read, run
from kpg.report import sha256

pytestmark = pytest.mark.unit


@pytest.fixture
def plan(tmp_path):
    sample(tmp_path)
    return read(tmp_path/"plan.json")


def _map(tmp_path, entities, units=ezdxf.units.M):
    doc = ezdxf.new("R2010", units=units)
    for layer in ("축", "검토"):
        doc.layers.add(layer)
    entities(doc.modelspace())
    doc.saveas(tmp_path/"원도.dxf")
    spec = dict(format="KPG-plan/1", name="검토 구간", base="원도.dxf", unit_m=True,
                horizontal_crs="합성 좌표계", roles={"검토": "wall"}, axis={"layer": "축"},
                start_m=0, interval_m=20, width=dict(left_m=2, right_m=2))
    return BaseMap(tmp_path/"원도.dxf"), spec


@pytest.mark.parametrize("side,left,right,roles,n", [
    ("both", 3., 3., {"건물", "담장", "지적경계"}, 5),
    ("left", 4.5, 1.5, {"건물", "지적경계"}, 4),
    ("right", 1.5, 4.5, {"건물", "담장"}, 3)])
def test_widen(plan, tmp_path, side, left, right, roles, n):
    base, spec = plan
    spec["width"]["side"] = side
    result = review(base, spec, tmp_path)
    assert result.issues == []
    assert len(result.conflicts) == n
    assert {r["role"] for r in result.conflicts} == roles
    assert len({r["handle"] for r in result.conflicts}) == len(roles)
    assert result.layout.road is result.layout.cut_m3 is result.layout.fill_m3 is None
    for i, row in enumerate(result.layout.plan["stations"]):
        assert row["left_edge"] == (10*i, left)
        assert row["right_edge"] == (10*i, -right)
        assert row["left_toe"] is row["right_toe"] is None


def test_reverse_and_asymmetric(plan, tmp_path):
    base, spec = plan
    spec.update(reverse=True, width=dict(left_m=1, right_m=3, target_m=6, side="both"), start_m=75.)
    result = review(base, spec, tmp_path)
    assert result.layout.plan["stations"][0]["left_edge"] == (100, -2)
    assert result.layout.plan["stations"][-1]["right_edge"] == (0, 4)
    assert result.layout.rows[-1]["station_m"] == 175


@pytest.mark.parametrize("change", [dict(left_m=0), dict(right_m=-1), dict(target_m=2),
                                    dict(target_m=None), dict(side="auto"), dict(side=[]), dict(left_m=True)])
def test_invalid_width(change):
    with pytest.raises(ValueError):
        widths(dict(dict(left_m=2., right_m=2., target_m=6., side="both"), **change))


@pytest.mark.parametrize("change", [
    dict(reverse=1), dict(unit_m=False), dict(horizontal_crs=""), dict(roles={"유령": "building"}),
    dict(roles={"건축물": "unknown"}), dict(interval_m=0), dict(start_m=-2), dict(axis={"points": [[0, 2]]}),
    dict(axis={"points": [[0, 0], [5, 5], [0, 5], [5, 0]]}),
    dict(axis={"points": [[0, 0], [0, 0]]}), dict(axis={"points": [[200, 200], [300, 200]]}),
    dict(axis={"layer": "기존 중심", "handles": ["000000"]}), dict(axis={"layer": "건축물"}),
    dict(axis={"points": [[1, 2], [3, 4]], "radius_m": -1}), dict(base_sha256="0"*64),
    dict(section=dict(sample_section(), removal_m=-1)),
    dict(width=dict(left_m=2., right_m=2.), section=sample_section())])
def test_invalid_inputs(plan, tmp_path, change):
    base, spec = plan
    with pytest.raises(ValueError):
        review(base, {**spec, **change}, tmp_path)


def test_layer_and_handles_keep_arc(tmp_path):
    def entities(m):
        axis = dict(layer="축")
        m.add_line((0, 0), (10, 0), dxfattribs=axis)
        m.add_arc((10, 10), 10, -90, 0, dxfattribs=axis)
        m.add_line((10, 0), (10, -8), dxfattribs=axis)
        m.add_line((16, 0), (18, 6), dxfattribs=dict(layer="검토"))
    base, spec = _map(tmp_path, entities)
    with pytest.raises(ValueError, match="갈림길"):
        review(base, spec, tmp_path)
    a, arc, _, other = base.features
    assert len(arc.vertices) == 2 < len(arc.shape.coords)
    for handles in ([], [a.handle]*2, [other.handle]):
        spec["axis"]["handles"] = handles
        with pytest.raises(ValueError):
            review(base, spec, tmp_path)
    spec["axis"]["handles"] = [arc.handle, a.handle]
    out, data = publish(base, spec, tmp_path)
    assert data["object_count"] == 1
    assert data["stations"][-1]["station_m"] == pytest.approx(10+5*pi)
    doc = ezdxf.readfile(out/"axis.dxf")
    assert doc.modelspace()[0].get_points("b")[1][0] == pytest.approx(tan(pi/8))
    assert any(q[0] for q in ezdxf.readfile(out/"combined.dxf").modelspace().query(
        'LWPOLYLINE[layer=="KPG_P_AXIS"]')[0].get_points("b"))


def test_draw_with_radius_and_corner(plan, tmp_path):
    base, spec = plan
    spec["axis"] = dict(points=[[0, -6], [30, -6], [30, 14]], radius_m=10)
    result = review(base, spec, tmp_path)
    assert result.layout.rows[-1]["station_m"] == pytest.approx(30+5*pi)
    assert result.layout.axis[1][2] == pytest.approx(tan(pi/8))
    spec["axis"]["radius_m"] = 0
    result = review(base, spec, tmp_path)
    assert result.layout.rows[-1]["station_m"] == 50
    assert any("이등분" in row for row in result.issues)


def test_closed_building_vs_parcel(tmp_path):
    def entities(m):
        m.add_line((0, 0), (10, 0), dxfattribs={"layer": "축"})
        m.add_lwpolyline([(-3,-5), (13,-5), (13,5), (-3,5)], close=True, dxfattribs={"layer": "검토"})
    base, spec = _map(tmp_path, entities)
    for role in ("parcel", "wall", "building"):
        spec["roles"]["검토"] = role
        assert len(review(base, spec, tmp_path).conflicts) == int(role == "building")


def test_contact_mid_interval_unclosed_and_hidden(tmp_path):
    def entities(m):
        m.add_line((0, 0), (10, 0), dxfattribs={"layer": "축"})
        for x, y in ((3, 2), (4, 2.002), (5, 2.01)):
            m.add_line((x, y), (x, 10), dxfattribs={"layer": "검토"})
        m.doc.layers.get("검토").off()
    base, spec = _map(tmp_path, entities)
    assert base.hidden == {"검토"}
    spec["roles"] = {"검토": "building"}
    report = review(base, spec, tmp_path)
    assert [h["status"] for h in report.conflicts] == ["교차·접촉", "근접 확인"]
    assert len([e for e in report.issues if "내부 검사 보류" in e]) == 3


def test_cad_skipped_collision_and_units(tmp_path):
    def entities(m):
        m.add_line((0, 0), (10, 0), dxfattribs={"layer": "축"})
        m.doc.layers.add("KPG_P_AXIS")
        m.doc.blocks.new("표지").add_circle((0, 0), 1.)
        m.add_blockref("표지", (5, 0), dxfattribs={"layer": "검토"})
    with pytest.raises(ValueError, match="단위"):
        _map(tmp_path, entities, ezdxf.units.MM)
    base, spec = _map(tmp_path, entities, 0)
    path, data = publish(base, spec, tmp_path)
    assert data["layers"]["AXIS"] == "KPG_P2_AXIS"
    assert any("INSERT" in w for w in data["issues"])
    assert any("미지정" in w for w in data["issues"])
    combined = ezdxf.readfile(path/"combined.dxf")
    assert len(combined.modelspace().query("INSERT")) == 1
    assert combined.units == ezdxf.units.M
    assert not combined.audit().has_errors


def test_output_and_replay(plan, tmp_path):
    base, spec = plan
    out, report = publish(base, spec, tmp_path, expected=review(base, spec, tmp_path))
    assert not (out/"road.json").exists() and report["cut_m3"] is None
    assert sha256(base.path) == sha256(out/"base.dxf") == base.digest
    assert report["object_count"] == 3 and len(report["stations"]) == 11
    assert all(p["cut_m2"] is None for p in report["stations"])
    for line in (out/"plan.sha256").read_text().splitlines():
        digest, name = line.split("  ")
        assert sha256(out/name) == digest
    with Image.open(out/"preview.png") as image:
        image.verify()
    doc = ezdxf.readfile(out/"combined.dxf")
    space = doc.modelspace()
    assert [e.dxf.text for e in space.query('TEXT[layer=="KPG_P_CHECK"]')] == [
        r["id"] for r in report["conflicts"]]
    for entity in base.doc.modelspace():
        saved = doc.entitydb[entity.dxf.handle]
        assert saved.dxf.layer == entity.dxf.layer
        if saved.dxftype() == "LWPOLYLINE":
            assert saved.get_points() == entity.get_points()
    assert not len(space.query('LWPOLYLINE[layer=="KPG_P_TOE_L"]'))
    with (out/"conflicts.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 5 and rows[0]["번호"] == "C001" and rows[0]["구분"] == "건물"
    again, replay = run(out/"plan.json", tmp_path)
    assert out != again and replay == report
    (out/"base.dxf").write_bytes(b"changed")
    with pytest.raises(ValueError, match="지문"):
        read(out/"plan.json")


def test_road_replay_and_link(plan, tmp_path):
    base, spec = plan
    spec["section"] = sample_section()
    folder, report = publish(base, spec, tmp_path)
    doc = Document(folder/"road.json")
    assert report["cut_m3"] == pytest.approx(114.91305948, abs=1e-7)
    assert report["cut_m3"] == doc.baseline["cut_m3"] and report["fill_m3"] == 0.
    assert report["mode"] == "road" and not report["issues"]
    assert any("사면" in h["zone"] for h in report["conflicts"])
    assert run(folder/"plan.json", tmp_path)[1] == report
    # 현황도가 연결판의 지형과 같은 경로여도 다른 폴더에 발행한 설정을 다시 열 수 있어야 한다.
    saved_base = BaseMap(folder/"base.dxf")
    link = {k: spec[k] for k in ("format", "name", "base", "unit_m", "roles", "horizontal_crs")}
    link["road"] = str(folder/"road.json")
    with pytest.raises(ValueError, match="좌표계"):
        review(saved_base, dict(link, horizontal_crs="임의"), tmp_path)
    out, linked = publish(saved_base, link, tmp_path)
    assert linked["stations"] == report["stations"]
    assert run(out/"plan.json", tmp_path)[1] == linked
    path = folder/"road.json"
    path.write_bytes(path.read_bytes()+b"\n")
    with pytest.raises(ValueError, match="지문"):
        run(out/"plan.json", tmp_path)


def test_stale_and_atomic(plan, tmp_path, monkeypatch):
    base, spec = plan
    expected = review(base, spec, tmp_path)
    spec["width"]["target_m"] = 7
    with pytest.raises(ValueError, match="미리보기"):
        publish(base, spec, tmp_path, expected=expected)
    monkeypatch.setattr("kpg.plan_task.combine", lambda *args: (_ for _ in ()).throw(ValueError("검산 실패")))
    with pytest.raises(ValueError, match="검산 실패"):
        publish(base, spec, tmp_path)
    assert not list(tmp_path.glob("*plan-*")) and not list(tmp_path.glob(".kpg-*"))
    base.path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="바뀌었"):
        publish(base, spec, tmp_path)


def test_cli(tmp_path):
    assert main(["design-plan", "--example", "--output", str(tmp_path)]) == 3
    p = next(tmp_path.glob("*/plan.json"))
    opts = ["design-plan", "--project", str(p), "--output", str(tmp_path)]
    spec = json.loads(p.read_bytes())
    spec["width"]["target_m"] = 3
    p.write_text(json.dumps(spec))
    assert main(opts) == 0
    spec["unit_m"] = False
    p.write_text(json.dumps(spec))
    assert main(opts) == 1


def test_corrupted_original_elevation_stops_publication(plan, tmp_path, monkeypatch):
    from kpg import plan_output

    original = plan_output.read_dxf

    def tampered(path):
        doc = original(path)
        if path.name == "combined.dxf":
            vertex = doc.modelspace().query("POLYLINE")[0].vertices[0]
            x, y, z = vertex.dxf.location
            vertex.dxf.location = x, y, z+.01
        return doc

    monkeypatch.setattr(plan_output, "read_dxf", tampered)
    with pytest.raises(ValueError, match="원본 객체"):
        publish(*plan, tmp_path)
    assert not list(tmp_path.glob("design-plan-*"))


def test_partial_terrain_and_bulge_envelope(tmp_path):
    def entities(m):
        m.add_line((0, 0), (20, 0), dxfattribs={"layer": "축"})
        # 두 끝점만 이은 현은 도로를 비킨다. 원호의 정중앙은 도로에 닿는다.
        m.add_lwpolyline([(5, 7, 1.), (15, 7, 0.)], format="xyb", dxfattribs={"layer": "검토"})
    base, spec = _map(tmp_path, entities)
    spec["axis"] = {"points": [[-5, 0], [20, 0]]}
    result = review(base, spec, tmp_path)
    assert any("일부" in w for w in result.issues)
    assert len(result.conflicts) == 1 and result.conflicts[0]["e_m"] == pytest.approx(10, abs=.11)


def test_no_actual_z_means_no_earthwork(tmp_path):
    def entities(m):
        m.add_line((0, 0), (20, 0), dxfattribs={"layer": "축"})
        for y in range(-12, 13):
            m.add_line((0, y), (20, y), dxfattribs={"layer": "검토"})
    base, spec = _map(tmp_path, entities)
    spec.update(section=dict(sample_section(), layer="검토", removal_m=0))
    with pytest.raises(ValueError, match="모든 표고가 0"):
        publish(base, spec, tmp_path)
    assert not list(tmp_path.glob("design-plan-*"))
