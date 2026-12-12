"""측량 원본 대신 높이와 면적을 손으로 확인할 수 있는 합성 자료로 검산한다."""
from concurrent.futures import CancelledError
import json
from math import sqrt
from threading import Event
from xml.etree import ElementTree

import ezdxf
import numpy as np
from PIL import Image
import pytest
import shapely

pytest.importorskip("scipy")
from conftest import csv_rows
from kpg import delivery, evidence, field_tasks, tin
from kpg.config import InputError
from kpg.report import sha256
from kpg.tin_mesh import triangulate

QUAD = [("A", 0, 0, 10), ("B", 5, 0, 11), ("C", 5, 5, 12), ("D", 0, 4, 10)]
NODES = QUAD + [("E", 2, 2, 11)]
PLAN = dict(edits=[dict(kind="move", id="E", xyz=[1.5, 2, 10.5])], breaklines=[["A", "C"]])
NS = {"l": "http://www.landxml.org/schema/LandXML-1.2"}


def table(path, rows, encoding="utf-8-sig"):
    data = ["id,e_m,n_m,z_m", *[",".join(map(str, row)) for row in rows]]
    path.write_text("\n".join(data)+"\n", encoding=encoding)
    return path


def instruction(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def run(tmp_path, nodes=NODES, plan=None, checks=None, **options):
    inputs = {"source": table(tmp_path / "표고 점.csv", nodes)}
    if plan is not None:
        inputs["plan"] = instruction(tmp_path / "편집.json", plan)
    if checks is not None:
        inputs["checks"] = table(tmp_path / "검증점.csv", checks)
    opts = {"datum": "합성 기준", **options}
    out = field_tasks.execute("tin", tmp_path / "결과", inputs=inputs, options=opts)
    return out, evidence.verify_result(out)["summary"]


def edges(out):
    return {tuple(sorted((row[p], row[q]))) for row in csv_rows(out / "faces.csv") if row["status"] == "used"
            for p, q in (("a", "b"), ("b", "c"), ("c", "a"))}


def test_true_locked_diagonal_cad_landxml_and_delivery(tmp_path):
    # ABCD에서 기본 들로네 대각선은 BD. 제약 AC를 넣으면 실제 면의 조합이 바뀐다.
    base, _ = run(tmp_path, QUAD)
    assert ("B", "D") in edges(base) and ("A", "C") not in edges(base)
    out, stats = run(tmp_path, QUAD, dict(breaklines=[["A", "C"]]))
    assert stats["constraints"] == 1 and stats["flips"] == 1
    assert stats["area_m2"] == 22.5 and stats["surface_m2"] > stats["area_m2"]
    assert ("B", "D") not in edges(out) and ("A", "C") in edges(out)
    assert csv_rows(out / "constraints.csv")[0]["adjacent_faces"] == "2"
    doc = ezdxf.readfile(out / "tin.dxf")
    assert doc.units == ezdxf.units.M and not doc.audit().errors
    triangles = list(doc.modelspace().query('3DFACE[layer=="KPG_TIN"]'))
    assert len(triangles) == 2
    line = doc.modelspace().query('LINE[layer=="KPG_BREAKLINE"]').first
    assert tuple(line.dxf.start) == (0, 0, 10) and tuple(line.dxf.end) == (5, 5, 12)
    tree = ElementTree.parse(out / "tin.xml")
    assert tree.find(".//l:CoordinateSystem", NS).attrib["epsgCode"] == "5187"
    points = {p.attrib["id"]: tuple(map(float, p.text.split())) for p in tree.findall(".//l:P", NS)}
    assert points["2"] == (0, 5, 11)
    for tri, element in zip(triangles, tree.findall(".//l:F", NS), strict=True):
        xml = [(e, n, z) for n, e, z in (points[i] for i in element.text.split())]
        np.testing.assert_allclose([tuple(v) for v in tri.wcs_vertices()[:3]], xml)
        assert tri.dxf.vtx2 == tri.dxf.vtx3
        a, b, c = np.array(xml)
        assert np.cross(b-a, c-a)[2] > 0
    with Image.open(out / "tin.png") as image:
        assert image.size == (1600, 1120) and image.format == "PNG"
        image.verify()
    for path in out.glob("*.csv"):
        assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    assert {s.split("/")[-1] for s in delivery.plan([out])} == {"tin.png", "tin.xml", "tin.dxf", "tin_checks.csv"}
    assert delivery.verify(delivery.create([out], tmp_path))["count"] == 4
    assert "합성 기준" not in (out / "tin_checks.csv").read_text(encoding="utf-8-sig")
    assert (base / "tin.dxf").exists() and base != out


def test_move_add_remove_and_order_of_edits(tmp_path):
    plan = dict(edits=[dict(kind="remove", id="E"), dict(kind="add", id="신규", xyz=[2, 1, 13]),
                       dict(kind="move", id="신규", xyz=[1.5, 2, 11])],
                breaklines=[["D", "신규", "B"]])
    source = table(tmp_path / "표고 점.csv", NODES)
    digest = sha256(source)
    out, stats = run(tmp_path, plan=plan)
    assert sha256(source) == digest
    assert stats["edits"] == 3 and stats["constraints"] == 2 and stats["nodes"] == 5
    edited = csv_rows(out / "edits.csv")
    assert [row["kind"] for row in edited] == ["remove", "add", "move"]
    assert float(edited[-1]["before_z_m"]) == 13 and float(edited[-1]["after_z_m"]) == 11
    nodes = csv_rows(out / "nodes.csv")
    assert nodes[-1]["id"] == "신규" and float(nodes[-1]["e_m"]) == 1.5
    assert ("B", "신규") in edges(out) and ("D", "신규") in edges(out)
    assert all(row["id"] != "E" for row in nodes)


def test_exact_plane_check_boundary_no_extrapolation_and_missing(tmp_path):
    # z = 2 E + N + 10, 수평 6 m², 실제 표면 6 sqrt(6) m².
    data = [("A", 0, 0, 10), ("B", 4, 0, 18), ("C", 0, 3, 13)]
    checks = [("X", 1, 1, 12.5), ("Y", 2, 1.5, 16.5), ("Z", 3, 3, 30)]
    out, s = run(tmp_path, data, checks=checks)
    assert s["faces"] == 1 and s["area_m2"] == 6 and s["surface_m2"] == pytest.approx(6*sqrt(6))
    assert s["longest_m"] == 5 and s["steepest_deg"] == pytest.approx(np.degrees(np.arctan(sqrt(5))))
    assert s["checked"] == 2 and s["checks"] == 3
    assert s["bias_m"] == pytest.approx(-.25) and s["rmse_m"] == pytest.approx(sqrt(1.25/2))
    residuals = csv_rows(out / "check_residuals.csv")
    assert [r["status"] for r in residuals] == ["used", "used", "outside"]
    assert float(residuals[0]["tin_m"]) == pytest.approx(13.)
    assert residuals[-1]["residual_m"] == "" and residuals[-1]["face"] == ""
    _, empty = run(tmp_path, data, checks=[checks[-1]])
    assert empty["checked"] == 0 and empty["bias_m"] is empty["rmse_m"] is None


def test_limit_filters_and_reject_orphaned_constraint(tmp_path):
    data = [("A", 0, 0, 0), ("B", 1, 0, 0), ("C", 0, 1, 0), ("D", 3, 1, 5)]
    out, s = run(tmp_path, data, max_edge=2., max_slope=40., checks=[("T", 2.5, .9, 0)])
    assert s["faces"] == s["rejected_faces"] == s["rejected_edge"] == s["rejected_slope"] == 1
    assert s["area_m2"] == .5 and s["used_nodes"] == 3 and s["checked"] == 0
    assert csv_rows(out / "faces.csv")[-1]["reason"] == "edge+slope"
    assert len(ezdxf.readfile(out / "tin.dxf").modelspace().query("3DFACE")) == 1
    with pytest.raises(InputError, match="유효한 면"):
        run(tmp_path, data, dict(breaklines=[["B", "D"]]), max_slope=40.)
    with pytest.raises(InputError, match="모든 삼각형"):
        run(tmp_path, data, max_edge=1.)


def test_split_existing_breakline_node_and_conflicting_height(tmp_path):
    points = QUAD + [("E", 2, 2, 10.8)]
    out, s = run(tmp_path, points, dict(breaklines=[["A", "C"]]))
    assert s["constraints"] == 2 and s["breaklines"] == 1
    assert [(r["start"], r["end"]) for r in csv_rows(out / "constraints.csv")] == [("A", "E"), ("E", "C")]
    with pytest.raises(InputError, match="표고가 다릅니다"):
        run(tmp_path, plan=dict(breaklines=[["A", "C"]]))
    with pytest.raises(InputError, match="교차"):
        run(tmp_path, QUAD, dict(breaklines=[["A", "C"], ["D", "B"]]))


def test_long_constraints_preserve_planar_topology_without_artificial_nodes():
    for seed in range(10):
        xyz = np.random.default_rng(seed).random((64, 3))
        xyz[:, 0] += 100000
        xyz[:, 1] += 200000
        lines = [[0, i] for i in range(1, 6)]
        mesh = triangulate(xyz, lines, 10., 90.)
        assert len(mesh.xyz) == 64 and len(mesh.constraints) == 5
        assert all(n in (1, 2) for n in mesh.incidence.values())
        polys = shapely.polygons(xyz[mesh.triangles, :2])
        together = shapely.union_all(polys)
        assert together.is_valid and together.area == pytest.approx(sum(mesh.area))
        assert together.area == pytest.approx(shapely.MultiPoint(xyz[:, :2]).convex_hull.area)


@pytest.mark.parametrize("plan", [
    {}, {"edits": {}}, {"edits": [{"kind": "add", "id": "A", "xyz": [2, 3, 4]}]},
    {"edits": [{"kind": "move", "id": "missing", "xyz": [1, 2, 3]}]},
    {"edits": [{"kind": "move", "id": "E", "xyz": [0, 0, 0]}]},
    {"edits": [{"kind": "remove", "id": "A", "xyz": [0, 0, 0]}]},
    {"edits": [{"kind": "add", "id": "Q", "xyz": [2, True, 3]}]},
    {"edits": [{"kind": "move", "id": "E", "xyz": [2, 2, float("nan")]}]},
    {"breaklines": [["B", "B"]]}, {"breaklines": [["A", "B"], ["B", "A"]]},
    {"breaklines": [["A", "other"]]}, {"breaklines": ["AB"]}, {"other": 1},
])
def test_refuse_invalid_edits(tmp_path, plan):
    with pytest.raises(InputError):
        run(tmp_path, plan=plan)
    assert not list((tmp_path / "결과").iterdir())


@pytest.mark.parametrize("options", [
    dict(datum="미확인"), dict(epsg=4326), dict(epsg=2263), dict(max_edge=0), dict(stride=2),
    dict(max_slope=91), dict(checks=[("A1", 0, 0, 12)]), dict(checks=[("A1", 1, 1, 0), ("B1", 1, 1, 0)]),
])
def test_reject_wrong_conditions(tmp_path, options):
    with pytest.raises(InputError):
        run(tmp_path, **options)


@pytest.mark.parametrize("nodes", [
    [], NODES[:2], NODES+[("F", 0, 0, 100)], NODES+[("A", 1, 2, 3)], NODES+[("=0", 2, 1, 5)],
    QUAD+[("F", 1, 2, "NaN")], [("A", 0, 1, 0), ("B", 0, 2, 4), ("C", 0, 4, 5)],
])
def test_reject_ambiguous_points(tmp_path, nodes):
    with pytest.raises(InputError):
        run(tmp_path, nodes)


def test_cp949_and_cancel(tmp_path, monkeypatch):
    from kpg import tin_output

    path = table(tmp_path / "한글.csv", QUAD+[("추가점", 2, 2, 8)], "cp949")
    cancel = Event()
    cancel.set()
    with pytest.raises(CancelledError):
        tin.build(path, tmp_path, datum="합성", cancel=cancel)
    cancel.clear()
    real = tin_output._tables

    def stop(*args):
        real(*args)
        cancel.set()

    monkeypatch.setattr(tin_output, "_tables", stop)
    output = tmp_path / "결과"
    with pytest.raises(CancelledError):
        field_tasks.execute("tin", output, inputs=dict(source=path), options={"datum": "합성"}, cancel=cancel)
    assert not list(output.iterdir())


def raster(path, grid):
    rasterio = pytest.importorskip("rasterio")
    pytest.importorskip("openpyxl")
    with rasterio.open(path, "w", driver="GTiff", width=grid.shape[1], height=grid.shape[0],
                       transform=rasterio.transform.from_origin(0, grid.shape[0], 1, 1),
                       crs="EPSG:5187", nodata=np.nan, dtype="float64", count=1) as ds:
        ds.write(grid, 1)
        ds.update_tags(vertical_datum="합성")
    return path


def test_surface_record_constraint_and_datum_crosscheck(tmp_path):
    source = raster(tmp_path / "지형.tif", np.full((6, 6), 10.))
    plan = instruction(tmp_path / "지형 편집.json", dict(edits=[
        dict(kind="breakline", vertices=[[.5, .5, 10], [5.5, 5.5, 13]], width=.55)]))
    surface = field_tasks.execute("surface-edit", tmp_path, inputs=dict(source=source, plan=plan), options={})
    inputs = dict(source=surface / "edited.tif", plan=surface / "surface.json")
    out = field_tasks.execute("tin", tmp_path, inputs=inputs, options={"datum": "합성"})
    stats = evidence.verify_result(out)["summary"]
    assert stats["constraints"] == 5 and stats["breaklines"] == 1
    assert stats["area_m2"] == 25 and stats["nodes"] == 36
    with pytest.raises(InputError, match="표고 기준"):
        field_tasks.execute("tin", tmp_path, inputs=inputs, options={"datum": "기준2"})
    with pytest.raises(InputError, match="좌표계"):
        field_tasks.execute("tin", tmp_path, inputs=inputs, options={"datum": "합성", "epsg": 5186})
    with pytest.raises(InputError, match="같은 지형"):
        field_tasks.execute("tin", tmp_path, inputs={**inputs, "source": source}, options={"datum": "합성"})
    (surface / "surface.json").write_bytes((surface / "surface.json").read_bytes()+b"\n")
    with pytest.raises(InputError, match="성과품"):
        field_tasks.execute("tin", tmp_path, inputs=inputs, options={"datum": "합성"})


def test_raster_stride_keeps_last_row_and_does_not_span_unobserved_cell(tmp_path):
    grid = np.full((6, 6), 10.)
    grid[1, 1] = np.nan
    source = raster(tmp_path / "결측.tif", grid)
    out = field_tasks.execute("tin", tmp_path, inputs=dict(source=source), options={"datum": "합성", "stride": 3})
    stats = evidence.verify_result(out)["summary"]
    assert stats["nodes"] == 9 and stats["rejected_nodata"] == 2
    assert stats["area_m2"] == pytest.approx(25-9)
    assert csv_rows(out / "nodes.csv")[-1]["id"] == "R6C6"


def test_rebuild_keeps_prior_edits_original_conditions_and_checks(tmp_path):
    from kpg import tin_session as ts
    out, _ = run(tmp_path, plan=PLAN, checks=[("K", 2.5, 2.5, 10.7)], max_edge=9.2)
    session = ts.open_result(out)
    assert session.lines == [["A", "C"]] and session.nodes["E"] == (1.5, 2., 10.5)
    digest = sha256(out / "task.json")
    newer = ts.rebuild(session, tmp_path, [dict(kind="move", id="E", xyz=[1.4, 2., 11.])],
                       [["A", "C"], ["D", "E"]])
    assert digest == sha256(out / "task.json") and newer != out
    second = ts.open_result(newer)
    assert second.lines == [["A", "C"], ["D", "E"]]
    assert second.options["max_edge"] == 9.2 and second.nodes["E"] == (1.4, 2, 11)
    assert second.source == session.source and second.checks == session.checks
    record = evidence.verify_result(newer)
    assert record["summary"]["edits"] == 2 and record["summary"]["checked"] == 1
    assert record["artifacts"]["tin_plan.json"] == record["inputs"]["plan"]["sha256"]
    assert len(json.loads((newer / "tin_plan.json").read_text(encoding="utf-8"))["edits"]) == 2
    assert not any(s.endswith(".json") for s in delivery.plan([newer]))
    # 이전 실행의 지시서를 수정해도 새 결과는 누적 사본으로 대조한다.
    (tmp_path / "편집.json").write_text("{}", encoding="utf-8")
    with pytest.raises(InputError, match="입력"):
        ts.open_result(out)
    assert ts.open_result(newer).lines == second.lines
    second.checks.write_text("다른 검증점", encoding="utf-8")
    with pytest.raises(InputError, match="입력"):
        ts.rebuild(second, tmp_path, [], second.lines)


def test_rebuild_surface_replays_added_vertices_without_filling_holes(tmp_path):
    from kpg import tin_session as ts
    grid = np.full((6, 6), 10.)
    grid[0, 0] = np.nan
    source = raster(tmp_path / "원본.tif", grid)
    plan = instruction(tmp_path / "지형 편집.json", dict(edits=[
        dict(kind="breakline", vertices=[[.25, .25, 10], [5.25, 5.25, 12]], width=.55)]))
    surface = field_tasks.execute("surface-edit", tmp_path, inputs=dict(source=source, plan=plan), options={})
    inputs = dict(source=surface / "edited.tif", plan=surface / "surface.json")
    out = field_tasks.execute("tin", tmp_path, inputs=inputs, options={"datum": "합성"})
    before = evidence.verify_result(out)["summary"]
    assert before["rejected_nodata"] > 0
    doc = ts.open_result(out)
    assert doc.lines[0][0] == "B1V1" and doc.lines[0][-1] == "B1V2"
    later = ts.rebuild(doc, tmp_path, [dict(kind="move", id="R6C6", xyz=[5.5, .5, 10.1])], doc.lines)
    again = ts.open_result(later)
    assert again.source == inputs["source"] and again.lines == doc.lines
    after = evidence.verify_result(later)["summary"]
    assert after["grid"] == before["grid"] and after["rejected_nodata"] == before["rejected_nodata"]
    assert "R1C1" not in again.nodes


def test_rebuild_failure_and_missing_output_artifact(tmp_path):
    from kpg import tin_session as ts
    out, _ = run(tmp_path, QUAD)
    session = ts.open_result(out)
    target = tmp_path / "새 결과"
    with pytest.raises(InputError, match="교차"):
        ts.rebuild(session, target, [], [["A", "C"], ["B", "D"]])
    assert not list(target.iterdir())
    record = evidence.verify_result(out)
    record["artifacts"].pop("faces.csv")
    record.pop("record_sha256")
    record["record_sha256"] = evidence.fingerprint(record)
    instruction(out / "task.json", record)
    with pytest.raises(InputError, match="검증"):
        ts.open_result(out)


def test_moved_demo_requires_explicit_replay(tmp_path):
    from kpg import tin_session as ts
    out, _ = run(tmp_path, plan=PLAN)
    # 같은 파일명이 다른 위치에 있어도 자동으로 그 자료를 쓰지 않는다.
    (tmp_path / "표고 점.csv").rename(out / "표고 점.csv")
    with pytest.raises(InputError, match="시기별 점검.yaml"):
        ts.open_result(out)


def test_edge_exactly_on_decimal_limit_at_large_easting():
    points = np.array([[500000., 600000., 0.], [500000.1, 600000., 0.], [500000.05, 600000.04, 0.]])
    assert triangulate(points, [], .1, 45.).accepted[0]
    with pytest.raises(InputError, match="모든 삼각형"):
        triangulate(points, [], .0999, 45.)
