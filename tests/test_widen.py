"""48-7~12 합성 반례. 발행한 도면과 수량의 기준을 외부 입력 없이 검산한다."""

from copy import deepcopy
from math import cos, pi, radians, sin, tan

import ezdxf
import pytest
from openpyxl import load_workbook
from shapely import LineString, Point, box

from designcore import widen
from designcore.model import Point as Vertex
from designcore.road import make_template
from designcore.road_items import build_items
from designcore.widen_overlap import footprint, overlaps
from designcore.widen_state import compare, index_sections
from kpg.design_document import Document
from kpg.design_road import run as road_run
from kpg.design_task import _save
from kpg.plan_base import BaseMap
from kpg.plan_sample import sample, sample_section
from kpg.plan_review import review
from kpg.widen_map import inventory, match_sources
from kpg.widen_run import calculate
from kpg.widen_sample import sample_widen
from kpg.widen_task import publish, run, verify

pytestmark = pytest.mark.unit


@pytest.fixture
def variable(tmp_path):
    spec = sample_widen(tmp_path)
    spec.pop("section")
    spec["interval_m"] = 50.0
    return BaseMap(tmp_path / "base.dxf"), spec


def _one(base, spec):
    return calculate(base, spec)[0]["options"]["A"]


def _fixed(base):
    path = base.path.with_name("정폭.dxf")
    doc = ezdxf.readfile(base.path)
    for e in doc.modelspace().query('LWPOLYLINE[layer=="기존 포장"]'):
        y = e[0][1]
        e.set_points([(-10, y), (110, y)])
    doc.saveas(path)
    return BaseMap(path)


def test_t01_t04_t05_closed_holes_and_overlap(variable):
    base, spec = variable
    report, views = calculate(_fixed(base), spec)
    for k, (left, right, building, wall, parcel) in zip(
        "ABC", [(3, 3, 5, 20, 98), (4.5, 1.5, 20, 0, 248), (1.5, 4.5, 10, 20, 0)]
    ):
        item = report["options"][k]
        r = item["totals"]
        assert not item["blockers"]
        assert r["plan_m2"] == 600 and r["added_m2"] == 300
        assert (r["building_m2"], r["wall_m"], r["parcel_m2"]) == (building, wall, parcel)
        assert r["contact_m"] == 0 and r["parcel_added_m2"] == parcel
        row = views[k].layout.plan["stations"][0]
        assert row["left_edge_m"] == -left and row["left_edge"] == (0, left)
        assert row["right_edge_m"] == right and row["right_edge"] == (0, -right)
        assert r["cut_m3"] is r["fill_m3"] is None


def test_t02_and_e_remeasure(variable):
    base, spec = variable
    report, _ = calculate(base, spec)
    options = report["options"]
    for k, expected in zip("ABC", [(2.8, 3.2), (3.8, 2.2), (1.8, 4.2)]):
        a = options[k]
        assert a["totals"]["removal_plan_m3"] == 35
        assert a["totals"]["existing_m2"] == 350
        w = a["widths"][1]
        assert (w["plan_left_m"], w["plan_right_m"]) == pytest.approx(expected)
    w = options["E"]["widths"][1]
    assert (w["left_m"], w["right_m"]) == pytest.approx((1.3, 2.7))
    assert w["removal_sha256"] != options["A"]["widths"][1]["removal_sha256"]
    spec["options"]["A"]["removal"]["ranges"] = [[-1.25, 1.25]]
    assert _one(base, spec)["totals"]["removal_plan_m3"] == 25


def test_8f_intersections_and_approved_split(variable):
    base, spec = variable
    spec["options"] = {"A": spec["options"]["A"]}
    spec["options"]["A"]["removal"]["ranges"] = [[1.6, 2.5]]
    a = _one(base, spec)
    assert a["transitions_m"] == pytest.approx([50 / 7, 650 / 7])
    assert a["totals"]["removal_station_m3"] == pytest.approx(3)
    assert a["totals"]["removal_plan_m3"] == pytest.approx(18 / 7, abs=1e-9)
    assert a["blockers"] and len(a["widths"]) == 3
    spec["options"]["A"]["extra_stations_m"] = a["transitions_m"]
    result = _one(base, spec)
    assert result["totals"]["removal_station_m3"] == pytest.approx(18 / 7)
    assert result["transitions_m"] == [] and not result["blockers"]


def test_8f_saturation_and_union(variable):
    base, spec = variable
    spec["options"]["A"]["removal"]["ranges"] = [[1.6, 1.85], [1.7, 2.0]]
    a = _one(base, spec)
    assert a["transitions_m"] == pytest.approx([50 / 7, 250 / 7, 450 / 7, 650 / 7])
    assert a["totals"]["removal_plan_m2"] == pytest.approx(160 / 7)


@pytest.mark.parametrize("key,expected", [("B", (64.5, 55.5)), ("C", (55.5, 64.5)), ("A", (60, 60))])
def test_t03_b_each_arc_and_near_facility(tmp_path, key, expected):
    # 우회전 사분원에서 끝 접선을 공유하는 좌회전 사분원으로 이어진다.
    doc = ezdxf.new("R2010", units=ezdxf.units.M)
    m = doc.modelspace()
    bulge = tan(pi / 8)
    for layer in ("축", "포장", "담장"):
        doc.layers.add(layer)
    for side, layer in [(0, "축"), (-1.5, "포장"), (1.5, "포장")]:
        m.add_lwpolyline(
            [(0, 20 + side, -bulge), (20 + side, 0, bulge), (40, -20 + side, 0)],
            "xyb",
            dxfattribs={"layer": layer},
        )
    p = (24.45 * cos(radians(85)), 24.45 * sin(radians(85)))
    m.add_point(p, dxfattribs={"layer": "담장"})
    path = tmp_path / "S.dxf"
    doc.saveas(path)
    spec = dict(
        format="KPG-widen/1",
        base="S.dxf",
        name="곡선",
        unit_m=True,
        horizontal_crs="합성",
        axis={"layer": "축"},
        interval_m=100,
        start_m=0,
        roles={"담장": "wall"},
        target_m=6,
        observed=dict(purpose="existing_observed", layer="포장", max_width_m=5),
        options={key: dict(removal=dict(ground_stage="before", ranges=None, depth_m=0.1))},
    )
    report, views = calculate(BaseMap(path), spec)
    a = report["options"][key]
    assert not a["blockers"], a["blockers"]
    assert [r["plan_m2"] / pi for r in a["segments"]] == pytest.approx(expected)
    assert [r["axis_m2"] / pi for r in a["segments"]] == pytest.approx([60, 60])
    if key == "B":
        assert footprint(views[key].layout.plan).contains(Point(p))
        assert a["details"][0]["touch"]
        edge = LineString(views[key].layout.plan["segments"][0]["left_edge"])
        assert 24.5 - edge.distance(Point(0, 0)) <= 0.00100001


@pytest.mark.parametrize("delta", [0.0, 1e-12, -1e-12])
def test_10d_edge_contact(delta):
    line = LineString([(40, -3 + delta), (60, -3 + delta)])
    zone = box(0, -3, 100, 3)
    totals, details, _ = overlaps(zone, zone, [("wall", "W", line, False)], {})
    assert totals == dict(wall_m=0.0, contact_m=20.0)
    assert details[0]["touch"]


def test_edge_and_interior_are_separate():
    zone = box(0, -3, 100, 3)
    line = LineString([(40, -3), (60, -3), (60, 2)])
    totals, _, _ = overlaps(zone, zone, [("wall", "W", line, False)], {})
    assert totals == dict(wall_m=5.0, contact_m=20.0)


def test_7e_handles_ocs_and_changed_sources(tmp_path):
    def create(path, sign):
        doc = ezdxf.new("R2010", units=ezdxf.units.M)
        space = doc.modelspace()
        d = dict(extrusion=(0, 0, sign))
        space.add_lwpolyline([(sign * 1, 3, sign * 0.2), (sign * 5, 4, 0)], "xyb", dxfattribs=d)
        space.add_circle((sign * 6, 0), 1, dxfattribs=d)
        space.add_arc((sign * 7, 0), 1, 0 if sign > 0 else 90, 90 if sign > 0 else 180, dxfattribs=d)
        doc.saveas(path)
        return BaseMap(path)

    east = create(tmp_path / "원도.dxf", 1)
    mirror = create(tmp_path / "반전.dxf", -1)
    for a, b in zip(east.features, mirror.features, strict=True):
        assert a.shape.hausdorff_distance(b.shape) < 1e-6
    old = inventory(east)
    first = east.doc.modelspace()[0]
    h = first.dxf.handle
    duplicate = first.copy()
    east.doc.modelspace().delete_entity(first)
    east.doc.modelspace().add_entity(duplicate)
    copy = tmp_path / "CAD 재저장.dxf"
    east.doc.saveas(copy)
    diff = match_sources(old, inventory(BaseMap(copy)))
    assert diff == [dict(layer="0", handle=h, candidates=[duplicate.dxf.handle], reason="원도 핸들 불일치")]


def test_t06_ambiguous_holds_adjacent_sections_and_manual_handles(variable):
    base, spec = variable
    valid = [f.handle for f in base.features if f.layer == "기존 포장"]
    doc = base.doc
    doc.modelspace().add_line((45, 3), (55, 3), dxfattribs={"layer": "기존 포장"})
    path = base.path.with_name("삼거리.dxf")
    doc.saveas(path)
    new = BaseMap(path)
    a = _one(new, spec)
    assert a["blockers"] and not a["totals"] and "issue" in a["widths"][1]
    assert "issue" not in a["widths"][0] and "issue" not in a["widths"][2]
    spec["observed"]["handles"] = valid
    assert _one(new, spec)["totals"]["plan_m2"] == 600


def test_7c_missing_block_and_7d_controls(variable):
    base, spec = variable
    base.doc.blocks.new("건물").add_circle((0, 0), 2, dxfattribs={"layer": "건축물"})
    base.doc.modelspace().add_blockref("건물", (30, 0))
    path = base.path.with_name("블록.dxf")
    base.doc.saveas(path)
    a = _one(BaseMap(path), spec)
    assert a["blockers"] and "building_m2" not in a["totals"]
    with pytest.raises(ValueError, match="현황 도형 목록"):
        inventory(base)


def test_7d_controls(variable):
    base, spec = variable
    spec["controls"] = dict(tolerance_m=0.001, pairs=[[0, 0, 0, 0], [100, 0, 100.01, 0]])
    with pytest.raises(ValueError, match="공통점"):
        calculate(base, spec)


@pytest.mark.parametrize("purpose", ["planned_target", "", None])
def test_no_unconfirmed_boundary(variable, purpose):
    base, spec = variable
    spec["observed"]["purpose"] = purpose
    with pytest.raises(ValueError, match="관측 전용"):
        calculate(base, spec)


def test_legacy_boundary_is_not_observation(tmp_path):
    spec = sample(tmp_path)
    spec["section"] = dict(sample_section(), removal_m=0)
    project = review(BaseMap(tmp_path / "base.dxf"), spec, tmp_path).layout
    from kpg.plan_layout import axis_document

    axis_document(project.axis).saveas(tmp_path / "axis.dxf")
    p = project.road
    p["pavement_boundary"] = dict(path="base.dxf", layer="기존 포장", max_width_m=8)
    path = tmp_path / "구판.json"
    _save(path, p)
    raw = path.read_bytes()
    original = Document(path).baseline
    _, report = road_run(path, tmp_path)
    assert report["boundary_migration"]["purpose"] == "planned_target"
    assert path.read_bytes() == raw
    p["pavement_boundary"]["purpose"] = "planned_target"
    _save(path, p)
    assert Document(path).baseline == original
    assert original["sections"][0]["left_width_m"] == 1.5
    p["pavement_boundary"]["purpose"] = "existing_observed"
    _save(path, p)
    row = Document(path).baseline["sections"][0]
    assert row["left_width_m"] == 3 and row["observed_left_m"] == 1.5


def test_9b_taper_and_station_direction(variable):
    base, spec = variable
    base = _fixed(base)
    spec["options"]["D"]["extra_stations_m"] = [35]
    a = calculate(base, spec)[0]["options"]
    assert [w["plan_left_m"] for w in a["D"]["widths"]] == pytest.approx([1.5, 1.5, 3, 4.5, 4.5])
    spec["reverse"] = True
    b = calculate(base, spec)[0]["options"]
    for name in ("building_m2", "wall_m", "parcel_m2", "added_m2"):
        assert a["B"]["totals"][name] == b["C"]["totals"][name]


def test_11d_12e_change_basis_and_approvals(variable):
    base, spec = variable
    base = _fixed(base)
    prior, _ = calculate(base, spec)
    a = prior["options"]["A"]
    a["approvals"] = {k: dict(section_sha256=v["digest"], reviewer="시험") for k, v in a["sections"].items()}
    shifted = dict(spec, axis=dict(points=[[5, 0], [105, 0]]))
    moved = calculate(base, shifted, prior)[0]["options"]["A"]
    assert len(moved["changes"]["sections"]["stale"]) == 3
    assert not moved["approvals"] and len(moved["prior_approvals"]) == 3
    revised = deepcopy(spec)
    del revised["roles"]["담장"]
    b = calculate(base, revised, prior)[0]["options"]["A"]
    assert b["changes"]["roles"]["stale"] == ["wall"]
    assert not b["changes"]["sections"]["stale"] and len(b["approvals"]) == 3
    assert "wall_m" not in b["totals"] and b["state"] == "재검토 필요"
    spec["options"]["A"]["corrections"] = [
        dict(station_m=50, left_m=1.6, right_m=1.5, reason="보정", source_sha256=a["widths"][1]["source_sha256"])
    ]
    after = calculate(base, spec, prior)[0]["options"]
    assert after["A"]["changes"]["sections"]["stale"] == ["S50/single"]
    assert len(after["A"]["approvals"]) == 2
    assert not after["B"]["changes"]["stale"]
    assert not after["E"]["approvals"]
    spec["options"]["A"]["corrections"][0]["source_sha256"] = "0" * 64
    assert "충돌" in _one(base, spec)["blockers"][0]


def test_11a_interval_keys_and_heading():
    rows = [
        dict(
            station_id=str(s),
            station_m=s,
            face=f,
            cut_m2=area,
            right_e=0.0,
            right_n=-1.0,
            e_m=s,
            n_m=0,
            left_width_m=2,
            right_width_m=2,
        )
        for s, f, area in [(0, "single", 2), (10, "before", 4), (10, "after", 8), (15, "single", 10)]
    ]
    widths = [dict(source_sha256="측선", removal_sha256="철거")] * 4

    def state():
        s, e = index_sections(rows, widths, axis_sha="노선", terrain_sha="지형", context="대안")
        return dict(sections=s, edges=e, digest="판")

    original = state()
    rows[2]["cut_m2"] = 9
    assert compare(original, state())["edges"]["stale"] == ["10/after -> 15/single"]
    rows[2]["cut_m2"] = 8
    rows[0]["right_n"] = 1.0
    assert compare(original, state())["sections"]["stale"] == ["0/single"]


def test_t09_signed_disjoint_removal_and_penetration():
    side = dict(width_m=3, slope_pct=0)
    template = make_template(dict(left=side, right=side, pavement_m=0))
    ground = (Vertex(-3, 100.0), Vertex(3, 100.0))
    items = build_items({})
    full = items.areas(template, ground, template.design(99.9), bands=([(-3, 3)], 0.2))
    assert full["cut_m2"] == 0
    assert 10 * full["fill_m2"] == pytest.approx(6)
    assert 10 * full["removal_m2"] == pytest.approx(12)
    signed = ([(-3, -2), (1, 2)], 0.2)
    partial = items.areas(template, ground, template.design(99.9), bands=signed)
    assert partial["removal_m2"] == pytest.approx(0.4)
    assert partial["fill_m2"] == pytest.approx(0.2)
    assert partial["cut_m2"] == pytest.approx(0.4)
    assert widen.bands([[-3, -2], [1, 1.5], [1.2, 2]]) == signed[0]


def test_t08_cache_and_terrain_guard(tmp_path):
    spec = sample_widen(tmp_path)
    base = BaseMap(tmp_path / "base.dxf")
    cache = {}
    initial, _ = calculate(base, spec, cache=cache)
    size = len(cache["sections"])
    spec["options"]["B"]["removal"]["ground_stage"] = "after"
    changed, views = calculate(base, spec, initial, cache=cache)
    assert changed == calculate(base, spec, initial)[0]
    assert size < len(cache["sections"]) < 2 * size
    assert not any(r["work_items"]["removal_m2"] for r in views["B"].layout.rows)
    spec["section"]["max_gap_m"] = 0.01
    a = _one(base, spec)
    assert a["blockers"] and a["totals"].get("cut_m3") is None


def test_12c_12e_verify_and_issue_guard(tmp_path):
    spec = sample_widen(tmp_path)
    spec["options"] = {"A": spec["options"]["A"]}
    base = BaseMap(tmp_path / "base.dxf")
    out, first = publish(base, spec, tmp_path)
    manifest = out / "comparison.json"
    assert verify(manifest)["options"]["A"]["totals"]["removal_plan_m3"] == 35
    assert (out / "A" / "combined.dxf").is_file()
    book = load_workbook(out / "comparison.xlsx", read_only=True)
    assert len(book.sheetnames) == 6
    book.close()
    altered = deepcopy(spec)
    del altered["roles"]["담장"]
    with pytest.raises(ValueError, match="입력이 바뀌"):
        publish(base, altered, tmp_path, previous=manifest, issue="A", reviewer="시험")
    issued, r = run(out / "widen.json", tmp_path, previous=manifest, issue="A", reviewer="합성검산")
    assert len(r["options"]["A"]["approvals"]) == 11
    assert (issued / r["selected"]["ledger"] / "ledger.xlsx").is_file()
    assert (issued / r["selected"]["drawings"] / "plan_world.dxf").is_file()
    (out / "A" / "combined.dxf").write_bytes(b"edited")
    with pytest.raises(ValueError, match="지문"):
        verify(manifest)


def test_unmeasured_vertex_and_recompute(variable):
    base, spec = variable
    spec["interval_m"] = 100
    a = _one(base, spec)
    assert a["missing_stations_m"] == [50.0] and a["blockers"]
    assert a["totals"]["removal_station_m3"] == 30
    spec["options"]["A"]["extra_stations_m"] = [50.0]
    assert _one(base, spec)["totals"]["removal_station_m3"] == 35


def test_no_silent_zero_for_unspecified_treatment(variable):
    base, spec = variable
    del spec["options"]["A"]["removal"]
    spec["section"] = dict(sample_section(), removal_m=0)
    a = _one(base, spec)
    assert a["blockers"] and a["totals"]["removal_plan_m3"] is a["totals"]["cut_m3"] is None
    spec["options"]["A"]["removal"] = dict(ranges=[], depth_m=0, ground_stage="before")
    assert _one(base, spec)["totals"]["removal_plan_m3"] == 0


def test_source_changed_review_and_regression(variable):
    base, spec = variable
    old = calculate(base, spec)[0]
    h = next(f.handle for f in base.features if f.layer == "담장")
    doc = ezdxf.readfile(base.path)
    original = doc.entitydb[h]
    copy = original.copy()
    space = doc.modelspace()
    space.delete_entity(original)
    space.add_entity(copy)
    new = base.path.with_name("다시 저장.dxf")
    doc.saveas(new)
    result = calculate(BaseMap(new), spec, old)[0]
    assert all(a["blockers"] for a in result["options"].values())
    assert result["source_changes"][0]["candidates"] == [copy.dxf.handle]


def test_bad_source_areas_are_not_zero(variable):
    base, spec = variable
    doc = ezdxf.readfile(base.path)
    doc.entitydb[next(iter(spec["holes"]))].closed = False
    new = base.path.with_name("필지 경계 누락.dxf")
    doc.saveas(new)
    a = _one(BaseMap(new), spec)
    assert "parcel_m2" not in a["totals"] and a["blockers"]


def test_11d_local_station_still_matching_after_axis_edit(variable):
    base, spec = variable
    base = _fixed(base)
    spec.update(axis=dict(points=[[0, 0], [50, 0], [100, 0]]), interval_m=25.0)
    before = calculate(base, spec)[0]
    spec["axis"]["points"][-1] = [100, 0.8]
    a = calculate(base, spec, before)[0]["options"]["A"]
    assert a["changes"]["sections"]["unchanged"] == ["S0/single", "S25/single"]
    assert "S50/single" in a["changes"]["sections"]["stale"]


def test_sagitta_warning_and_radius_guard():
    boundary = box(0, -3, 100, 3)
    _, _, notes = overlaps(boundary, boundary, [("wall", "1", Point(1, 3.001), False)], {}, curved=True)
    assert "분할 근사" in notes[0]
    with pytest.raises(ValueError, match="반지름"):
        widen.strip_area(10, 0.05, -20, 1, -19, 1)
