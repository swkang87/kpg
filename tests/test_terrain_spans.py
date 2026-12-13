"""49-5, 49-6. 구간 내부 결측과 횡단에 닿지 않는 국소 보완을 각각 검증한다."""

from copy import deepcopy
import json

import pytest
import shapely

from kpg import design_coverage, design_ledger, design_road, terrain_link, tin, road_sheets
from kpg.design_document import Document
from kpg.design_ground import _patches
from kpg.plan_base import BaseMap
from kpg.report import write_csv, sha256
from kpg.terrain_select import select
from kpg.widen_sample import sample_terrain
from kpg.widen_run import calculate
from kpg.widen_task import run, verify

pytestmark = pytest.mark.unit


def test_missing_span_and_reopen(tmp_path):
    sample_terrain(tmp_path)
    out, report = run(tmp_path / "widen.json", tmp_path)
    opts = report["options"]
    for k, missing in zip("ABCDE", [2, 4, 0, 3.95, 2]):
        opt = opts[k]
        assert opt["totals"]["missing_m2"] == pytest.approx(missing)
        assert len(opt["sections"]) == 11 and len(opt["edges"]) == 10
        if k == "C":
            assert opt["totals"]["cut_m3"] == 150 and not opt["blockers"]
            continue
        assert opt["totals"]["cut_m3"] is None
        assert opt["totals"]["subtotal_cut_m3"] == 135
        assert opt["totals"]["missing_length_m"] == 10
        (gap,) = [r for r in opt["coverage"]["intervals"] if r["blocked"]]
        assert gap["gap_extent_m"] == pytest.approx({"A": 1, "B": 2, "D": 2, "E": 1}[k])
        assert gap["start_m"] == 40 and gap["end_m"] == 50
        assert shapely.from_wkt(gap["missing_wkt"]).area == pytest.approx(missing)
        assert (out / k / "supplement.csv").stat().st_size > 120
    w = opts["E"]["widths"][4]
    assert w["position"][1] == 0.5
    assert [w[x + "_m"] for x in ("observed_left", "observed_right", "plan_left", "plan_right")] == [
        1.0,
        2.0,
        2.5,
        3.5,
    ]
    assert shapely.box(44, 2, 46, 4).intersection(shapely.box(0, -2.5, 100, 3.5)).area == 3
    project = out / "A" / "road.json"
    draft, raw = design_road.run(project, tmp_path)
    assert not raw["quantity_complete"] and not raw["summaries"] and not (draft / "fieldbook.csv").exists()
    assert raw["terrain_coverage"]["missing_m2"] == 2
    assert all(r["ground"] for r in raw["sections"])
    assert raw["sections"][5]["cut_m3"] is None and raw["sections"][6]["cut_m3"] == 15
    for fn in (design_ledger.run, road_sheets.run):
        with pytest.raises(ValueError, match="지형 결측"):
            fn(project, tmp_path)
    prev = out / "comparison.json"
    assert verify(prev)["input_sha256"] == report["input_sha256"]
    again, other = run(out / "widen.json", tmp_path, previous=prev)
    assert not other["comparison_stale"]
    assert all(not item["changes"]["stale"] for item in other["options"].values())
    (again / "A" / terrain_link.FILE).write_bytes(b"changed")
    with pytest.raises(ValueError, match="지문"):
        verify(again / "comparison.json")
    with pytest.raises(ValueError, match="SHA"):
        Document(again / "A" / "road.json")
    with pytest.raises(ValueError, match="보류"):
        run(out / "widen.json", tmp_path, previous=prev, issue="A", reviewer="시험")
    _, issued = run(out / "widen.json", tmp_path, previous=prev, issue="C", reviewer="시험")
    assert len(issued["options"]["C"]["edge_approvals"]) == 10


def test_coverage_source_limits_and_internal_gap(tmp_path):
    spec = sample_terrain(tmp_path)
    settings = dict(
        format="KPG-coverage/1",
        alignment_id="axis",
        horizontal_crs="EPSG:5187",
        vertical_datum="합성",
        terrain=spec["terrain"],
        max_slope_deg=85,
        max_edges_m=[99],
        text_verified=True,
        stations=[
            dict(
                station_id=str(x),
                station_m=x,
                e_m=x,
                n_m=0,
                right_e=0,
                right_n=-1,
                surface="포장",
                widths={"포장": [-3, 3]},
            )
            for x in (40, 50)
        ],
    )
    path = tmp_path / "coverage.json"
    path.write_text(json.dumps(settings))
    _, record = design_coverage.run(path, tmp_path)
    (row,) = [r for r in record["intervals"] if r["work_item"] == "포장"]
    assert row["missing_m2"] == 2 and row["blocked"] and not row["connected"]
    settings["stations"].insert(1, dict(settings["stations"][0], station_m=45, e_m=45, station_id="45"))
    path.write_text(json.dumps(settings))
    _, record = design_coverage.run(path, tmp_path)
    (middle,) = [r for r in record["rows"] if r["station_m"] == 45 and r["work_item"] == "포장"]
    assert not middle["covered"] and middle["valid_m"] == pytest.approx(5.0)


def _points(folder, spec, *, peak=0.0, centre=False):
    folder.mkdir()
    rows = [
        dict(id=f"P{i}_{j}", e_m=i, n_m=j, z_m=100.30 + peak * max(0.0, 1 - abs(i - 50) / 10))
        for i in range(0, 101, 2)
        for j in (-3, -1, 1, 3)
    ]
    if centre:
        rows.append(dict(id="centre", e_m=45.0, n_m=0.0, z_m=100.30))
    path = folder / "source.csv"
    write_csv(path, tuple(rows[0]), rows)
    out = folder / "out"
    out.mkdir()
    tin.build(path, out, datum="합성", max_edge=4.0)
    spec["terrain"] = select(out, "pre_demo", "시험", "본선 전폭")


def test_quantity_and_stage(tmp_path):
    spec = sample_terrain(tmp_path, missing=False)
    spec["options"] = {"A": spec["options"]["A"]}
    base = BaseMap(tmp_path / "base.dxf")
    cache = {}
    _points(tmp_path / "flat", spec)
    first = calculate(base, spec, cache=cache)[0]
    assert first["options"]["A"]["totals"]["cut_m3"] == 150
    _points(tmp_path / "peak", spec, peak=0.05)
    a = calculate(base, spec, first, cache=cache)[0]
    assert a == calculate(base, spec, first)[0]
    opt = a["options"]["A"]
    assert opt["totals"]["cut_m3"] == pytest.approx(153)
    assert opt["totals"]["removal_axis_m3"] == pytest.approx(30)
    spec["terrain"]["stage"] = "post_demo"
    wrong = calculate(base, spec)[0]["options"]["A"]
    assert not wrong["totals"] and "이중" in wrong["blockers"][0]
    spec["options"]["A"]["removal"]["ground_stage"] = "after"
    after = calculate(base, spec)[0]["options"]["A"]
    assert after["totals"]["cut_m3"] == pytest.approx(183) and after["totals"]["removal_axis_m3"] == 30


def test_interior_patch_only_one_edge_stale(tmp_path):
    spec = sample_terrain(tmp_path, missing=False)
    spec["options"] = {"A": spec["options"]["A"]}
    base = BaseMap(tmp_path / "base.dxf")
    _points(tmp_path / "orig", spec, centre=True)
    before, view = calculate(base, spec)
    previous = before["options"]["A"]
    previous["edge_approvals"] = {k: dict(edge_sha256=v) for k, v in previous["edges"].items()}
    from pathlib import Path

    nodes, mesh, _ = terrain_link.read(Path(spec["terrain"]["path"]))
    pt = dict(id="obs", role="patch", target_id="centre", surface="포장", e_m=45.0, n_m=0.0, z_m=100.18)
    edit = dict(
        id="보완",
        reviewer="검토",
        reason="실측",
        boundary=[[43.9, -1.1], [46.1, -1.1], [46.1, 1.1], [43.9, 1.1]],
        samples=["obs"],
    )
    _, changed, log = _patches([edit], {"obs": pt}, nodes, mesh, spec["terrain"], dict(block_m=5))
    assert len(log[0]["faces"]) == 4
    new = tmp_path / "new.kpgtin"
    terrain_link._save(new, changed.link)
    spec["terrain"].update(path=str(new), sha256=sha256(new))
    after, newview = calculate(base, spec, before)
    opt = after["options"]["A"]
    assert previous["totals"]["cut_m3"] == opt["totals"]["cut_m3"] == 150
    assert len(opt["changes"]["sections"]["unchanged"]) == 11
    assert opt["changes"]["edges"]["stale"] == ["S40/single -> S50/single"]
    assert len(opt["edge_approvals"]) == 9 and len(opt["prior_edge_approvals"]) == 1
    assert sum(r["terrain_delta_m3"] for r in opt["coverage"]["intervals"]) == pytest.approx(-0.16)
    assert all(a["ground"] == b["ground"] for a, b in zip(view["A"].layout.rows, newview["A"].layout.rows))
    bad = deepcopy(edit)
    bad["boundary"][0] = [44.5, -1.1]
    with pytest.raises(ValueError):
        _patches([bad], {"obs": pt}, nodes, mesh, spec["terrain"], dict(block_m=5))


def test_plan_ui_and_saved_inputs(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from kpg.plan_dialog import PlanDialog
    from kpg import plan_task, terrain_select
    from kpg.plan_review import review

    app = QApplication.instance() or QApplication([])
    spec = sample_terrain(tmp_path)
    base = BaseMap(tmp_path / "base.dxf")
    spec = terrain_select.resolve_input(spec, tmp_path)
    spec.update(format="KPG-plan/1", width={"left_m": 3.0, "right_m": 3.0})
    for name in ("observed", "holes", "options", "target_m"):
        del spec[name]
    dlg = PlanDialog()
    try:
        dlg._mount(base, spec, False)
        dlg.timer.stop()
        assert not dlg.section_fields["layer"].isEnabled() and dlg.fixed_edges.isChecked()
        assert dlg.config(observing=True)["terrain"]["sha256"] == spec["terrain"]["sha256"]
        config = dlg.config()
        result = review(base, config, tmp_path)
        assert result.layout.cut_m3 is None
        folder, record = plan_task.publish(base, config, tmp_path, expected=result)
        assert record["terrain_coverage"]["missing_m2"] == 2
        assert not Document(folder / "road.json").baseline["quantity_complete"]
        _, copy = plan_task.read(folder / "plan.json")
        assert copy["terrain"]["sha256"] == spec["terrain"]["sha256"]
    finally:
        dlg.close()
        dlg.deleteLater()
        app.processEvents()


def test_curve_uncertainty_and_zero_length(tmp_path):
    from kpg.terrain_span import SurfaceIndex, _review
    from pathlib import Path

    spec = sample_terrain(tmp_path, missing=False)
    _, mesh, _ = terrain_link.read(tmp_path / Path(spec["terrain"]["path"]))
    index = SurfaceIndex(mesh)
    left = [(0, 5.9995), (5, 5.9995)]
    right = [(0, 0), (5, 0)]
    a = dict(station_m=0, face="before", ground=True, right_e=0, right_n=-1)
    b = dict(station_m=0, face="after", ground=True, right_e=0, right_n=-1)
    _review(index, a, b, [], [])
    assert "terrain_span" not in b
    b.update(station_m=5, face="single")
    _review(index, a, b, left, right, True)
    assert b["terrain_span"]["blocked"] and "곡선" in b["terrain_span"]["reason"]
    assert b["terrain_span"]["missing_m2"] == 0
    a["issue"] = "사면 미교차"
    _review(index, a, b, left, right)
    assert b["terrain_span"]["blocked"]
