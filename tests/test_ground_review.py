"""111~120차. 합성 점군·현황도 대조와 블록 종단의 실제 교점."""
import csv
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from kpg.design_document import Document
from kpg.design_ground_stats import COLUMNS
from kpg.ground_review import GroundReview, export, independent, reference
from kpg.report import write_csv
from kpg.site_profile import Profiles, crossing, profile

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def road(tmp_path_factory):
    pytest.importorskip("laspy")
    pytest.importorskip("rasterio")
    from kpg.ground_example import example
    path = tmp_path_factory.mktemp("합성지면")
    return path, example(path/"도로")


def test_side_ditch_two_sources_and_surface_statistics(road, tmp_path):
    path, doc = road
    base = deepcopy(doc.baseline)
    engine = GroundReview(doc.terrain)
    pts, dropped = independent(path/"도로/검산.csv", doc.terrain.mesh)
    ref = reference(doc, doc.initial, doc.files["alignment"], "지형선", 3.)
    assert not dropped and len(pts) == 44
    row = base["sections"][3]
    result = engine.inspect(row, 3, ref, pts)
    assert {s[-1] for s in result["tin"]} == {"관측 격자 기반", "보간 칸 영향"}
    assert not result["blocked"]
    assert result["common_m"] == pytest.approx(6)
    assert result["tin_gap_m"] == result["dxf_gap_m"] == 0
    assert result["other"]["cut_m3"] == pytest.approx(13.8)
    assert row["cut_m3"] == pytest.approx(12.610086135)
    assert row["fill_m3"] == pytest.approx(.010086135)
    assert len(result["samples"]) == 4
    ditch = result["samples"][-1]
    assert ditch["offset_m"] == 2.25
    assert ditch["survey_step_m"] == pytest.approx(-.246)
    assert ditch["tin_step_m"] == pytest.approx(-.246)
    assert ditch["dxf_step_m"] == pytest.approx(-.006)
    paved = next(r for r in result["stats"] if r["surface"] == "포장")
    assert paved["count"] == 3
    assert paved["tin_mae_m"] == pytest.approx(0.)
    assert paved["dxf_mae_m"] == pytest.approx(.08)
    assert doc.baseline == base == doc.preview(doc.initial)
    out = tmp_path/"측선.csv"
    export(out, row, result)
    with out.open(encoding="utf-8-sig") as f:
        assert [float(r["offset_m"]) for r in csv.DictReader(f)] == [-1.25, 0., 1.75, 2.25]
    with pytest.raises(ValueError, match="측선"):
        engine.inspect(row, 2, ref, pts)


def test_gap_is_not_a_zero_observation(road):
    path, doc = road
    ref = reference(doc, doc.initial, doc.files["alignment"], "지형선", 1.)
    points, _ = independent(path/"도로/검산.csv", doc.terrain.mesh)
    row = doc.baseline["sections"][5]
    result = GroundReview(doc.terrain).inspect(row, 5, ref, points)
    assert result["common_m"] == 0
    assert result["dxf_gap_m"] == pytest.approx(6)
    assert not result["stats"] and result["other"]["cut_m3"] is None
    assert all(p["dxf_error_m"] is None for p in result["samples"])
    assert {s[-1] for s in result["tin"]} == {"관측 격자 기반"}


def test_excluded_ties_and_patch_history(tmp_path):
    path = tmp_path/"실측.csv"
    patch = dict(id="x", e_m=1, n_m=2)
    mesh = SimpleNamespace(link={"revisions": [{"patches": [patch]}]})
    pts = [dict(id=name, role=role, zone="A", e_m=e, n_m=2, z_m=30, surface="포장",
                observation_id=uid, step_id=step) for name, role, e, uid, step in (
                    ("x", "section", 0, "old", ""), ("a", "section", 1, "new", "P"),
                    ("b", "section", 2, "b", "P"), ("g", "gcp", 3, "c", ""),
                    ("d", "section", 4, "c", ""), ("e", "section", 5, "e", ""))]
    write_csv(path, COLUMNS+("observation_id",), pts)
    items, count = independent(path, mesh)
    assert count == 5 and [p["id"] for p in items] == ["e"]


def test_profiles_compare_only_same_position():
    doc = Document(Path(__file__).parents[1]/"examples/design/site.json")
    state = deepcopy(doc.initial)
    state.project["blocks"][0]["elevation_m"] += .1
    panels = Profiles(doc, state.project)
    a, b = [r for r in doc.preview(state)["rows"] if r["station_m"] == 20]
    _, rows, old, hit = panels.at(a)
    assert hit["offset_m"] == -12
    assert hit["cut_height_m"] == pytest.approx(.894)
    assert crossing(old, 20)["cut_height_m"] == pytest.approx(.994)
    other = panels.at(b)[-1]
    assert other["offset_m"] == 11.5 and other["cut_height_m"] == pytest.approx(-1.178)
    state.project["axis"].update(start=[0, 1], end=[80, 1])
    assert not Profiles(doc, state.project).at(a)[2]


def test_triangle_no_artificial_midpoint():
    doc = Document(Path(__file__).parents[1]/"examples/design/site.json")
    axis = doc.initial.project["axis"]
    block = dict(id="A", boundary=[[10, 0], [70, 0], [10, 18]], elevation_m=49)
    rows = profile(axis, block, doc.terrain)
    assert crossing(rows, 20)["offset_m"] == pytest.approx(-6)
    assert crossing(rows, 50)["e_m"] == pytest.approx(50)
    assert crossing(rows, 60) is None
    blank = profile(axis, block, SimpleNamespace(section=lambda *args: ()))
    assert crossing(blank, 20)["cut_height_m"] is None


@pytest.fixture(scope="module")
def range_case(road):
    path, doc = road
    ref = reference(doc, doc.initial, doc.files["alignment"], "지형선", 3.)
    points, _ = independent(path/"도로/검산.csv", doc.terrain.mesh)
    return GroundReview(doc.terrain), doc.baseline["sections"], ref, points


def test_range_subtotal_and_unavailable_span(range_case):
    from kpg.ground_range import compare
    engine, rows, ref, points = range_case
    result = compare(engine, rows, 2, 3, ref, points)
    assert result["count"] == 8 and len(result["outside"]) == 36
    assert result["sections"][0]["tin_cut_m3"] is None
    assert result["totals"]["tin_cut_m3"] == pytest.approx(rows[3]["cut_m3"])
    assert result["totals"]["dxf_cut_m3"] == pytest.approx(13.8)
    assert "보간" in result["sections"][1]["note"]
    single = compare(engine, rows, 3, 3, ref, points)
    assert all(v is None for v in single["totals"].values())
    gap = deepcopy(rows)
    gap[5]["terrain_span"] = {"blocked": True}
    result = compare(engine, gap, 4, 6, ref, points)
    assert result["totals"]["tin_cut_m3"] is None
    assert result["totals"]["dxf_cut_m3"] == pytest.approx(27.6)
    with pytest.raises(ValueError, match="순서"):
        compare(engine, rows, 3, 2, ref)


def test_range_same_station_two_faces(range_case):
    from kpg.ground_range import compare
    engine, rows, ref, points = range_case

    def faces(items):
        a = dict(items[3], face="before")
        b = dict(a, face="after", length_m=0., cut_m3=0., fill_m3=0.)
        return [items[2], a, b, items[4]]
    result = compare(engine, faces(rows), 0, 3, (ref[0], faces(ref[1])), points)
    assert result["count"] == 12
    assert result["sections"][2]["tin_cut_m3"] == 0
    assert result["sections"][2]["note"].endswith("전후 중복")
    assert result["totals"]["dxf_cut_m3"] == pytest.approx(27.6)
    assert sum(r["total"] for r in result["surfaces"]) == 12


def test_range_workbook_and_partial_gaps(range_case, tmp_path):
    from openpyxl import load_workbook
    from kpg.ground_book import publish
    from kpg.ground_range import compare
    from kpg.evidence import read_record
    engine, rows, ref, points = range_case
    result = compare(engine, rows, 0, 10, ref, points)
    assert result["count"] == 44
    assert result["surfaces"][0]["dxf_mae_m"] == pytest.approx(.08)
    assert result["surfaces"][2]["count"] == 0 and "tin_mae_m" not in result["surfaces"][2]
    root = publish(tmp_path, result, dict(dxf="=test"))
    book = load_workbook(root/"ground_review.xlsx")
    assert book["입력 기록"]["B2"].data_type == "s"
    assert book["구간 토량"].max_row == 11 and book["실측 대조"].max_row == 45
    assert book["검토 요약"]["B6"].value == pytest.approx(126.10086135)
    assert book["RP 동일 지반"]["F2"].value is None
    assert 'COUNT(E2:F2)=2' in book["RP 동일 지반"]["G2"].value
    book.close()
    assert read_record(root/"ground_review.json")["count"] == 44
    with pytest.raises(ValueError, match="바깥"):
        publish(root, result, {}, protected=[root])

    def fail():
        raise ValueError("변경")
    with pytest.raises(ValueError, match="변경"):
        publish(tmp_path, result, {}, verify=fail)
    assert list(tmp_path.iterdir()) == [root]


def test_vertical_steps_never_counted_as_two_heights(range_case):
    engine, rows, ref, points = range_case
    pair = [dict(p, n_m=-2.25) for p in points if p["step_id"] == "D30"]
    data = engine.inspect(rows[3], 3, ref, pair)
    assert len(data["samples"]) == 2 and not data["stats"]
    assert all(s["hold"] == "동일 횡거리 단차" and s["tin_error_m"] is None for s in data["samples"])


def test_prior_patch_id_position_and_history_damage(road, tmp_path):
    from kpg import observation_history
    from kpg.ground_review import screen_survey
    from kpg.design_ground_stats import survey_points
    from kpg.report import sha256
    src, doc = road
    path = src/"도로/검산.csv"
    mesh, design = doc.terrain.mesh, doc.initial.project
    prior = survey_points(path)
    prior = {k: dict(prior[k], role="patch") for k in ("S30-1", "S30-2")}
    prior["S30-1"]["e_m"] += 5
    prior["S30-2"]["observation_id"] = "moved-id"
    spec = dict(observation_history=dict(path="기록", initialize=True))
    observation_history.append(observation_history.prepare(tmp_path, spec, prior, sha256(path), design, mesh, []))
    history = tmp_path/"기록"
    snapshot = screen_survey(path, mesh, design, history)
    assert {row[0] for row in snapshot["excluded"]} == {"S30-1", "S30-0", "S30-2"}
    assert len(snapshot["points"]) == 41 and snapshot["history"]
    assert len(list(history.iterdir())) == 1
    with pytest.raises(ValueError, match="기준"):
        screen_survey(path, mesh, dict(design, vertical_datum="다름"), history)
    record = history/"00000001.json"
    # Windows 기본 인코딩과 줄바꿈에 관계없이 관측 ID만 바꾼다.
    record.write_bytes(record.read_bytes().replace(b"moved-id", b"other-id"))
    with pytest.raises(ValueError, match="지문"):
        screen_survey(path, mesh, design, history)


def test_range_navigation_restore_and_changed_inputs(road, range_case, tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    pytest.importorskip("qtawesome")
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from kpg.design_editor import DesignEditor
    from kpg.ground_review_dialog import GroundDialog
    from kpg.ground_range_dialog import RangeDialog
    from kpg.ground_range import compare
    from kpg.report import sha256
    app = QApplication.instance() or QApplication([])
    src, doc = road
    ed = DesignEditor()
    ed._mount(doc)
    ed.select(3)
    v = GroundDialog(ed)
    path = tmp_path/"실측.csv"
    path.write_bytes((src/"도로/검산.csv").read_bytes())
    v.ref = range_case[2]
    dxf = doc.files["alignment"]
    v.reference_file = dxf, "지형선", 3., sha256(dxf)
    v.set_survey(path)
    v.accept()
    v = GroundDialog(ed)
    assert v.ref and len(v.points) == 44
    batch = RangeDialog(v)
    batch.result = compare(v.engine, v.rows, 1, 4, v.ref, v.points)
    batch.show_rows()
    batch.table.sortItems(9, Qt.DescendingOrder)
    batch.table.selectRow(0)
    batch.jump()
    assert batch.target == 3
    path.write_bytes(path.read_bytes()+b"\n")
    with pytest.raises(ValueError, match="바뀌"):
        v.verify()
    v.accept()
    fresh = GroundDialog(ed)
    assert fresh.ref and not fresh.points
    fresh.reject()
    ed.close()
    app.processEvents()
