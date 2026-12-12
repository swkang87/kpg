"""두 철거 방식과 원표·횡단 대조를 합성 프로젝트로 끝까지 검증한다."""
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from kpg.__main__ import main
from kpg.design_reconcile import run

pytestmark = pytest.mark.unit
EXAMPLE = Path(__file__).parents[1] / "examples/design/reconcile.json"
POST, CLIP = "post_demo_ground", "cut_clip_only"


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def project():
    return json.loads(EXAMPLE.read_bytes())


def test_cli_separates_waste_and_deduction(tmp_path):
    assert main(["design-reconcile", "--project", str(EXAMPLE), "--output", str(tmp_path)]) == 3
    folder, = tmp_path.iterdir()
    result = json.loads((folder / "comparison.json").read_bytes())
    for mode, fill in ((POST, 6), (CLIP, 0)):
        t = result["totals"][mode]
        assert (t["cut_m3"], t["waste_m3"], t["fill_m3"], t["cut_deduction_m3"]) == (0, 12, fill, 6)
    assert result["effects"] is None and result["demolition_policy"] is None
    assert "0.1 m" in (folder / "decision.md").read_text(encoding="utf-8")
    book = load_workbook(folder / "comparison.xlsx", read_only=True)
    try:
        assert len(book.sheetnames) == 9
        assert all(c.data_type != "f" for sheet in book for row in sheet for c in row)
    finally:
        book.close()


def test_diagnostic_is_not_a_policy(tmp_path, project):
    project["diagnose_omission"] = True
    for s in project["stations"]:
        s["reference"]["ground"] = [[-3, 100.1], [3, 100.1]]
    folder, res = run(save(tmp_path / "측점 원본.json", project), tmp_path)
    e = res["effects"]
    assert e["original"] == 6 and e["baseline"] == 0 and e["combined"] == 12
    assert e["interaction"] == 6 and e["confirmed_residual"] is None
    assert res["totals"][POST]["cut_m3"] == 0
    assert len(e["orders"]) == 2
    book = load_workbook(folder / "comparison.xlsx", read_only=True)
    try:
        observed = {r[1]: r[3] for r in book["조건 시험"].values if r[1]}
        assert observed["총상호작용 I"] == 6
    finally:
        book.close()


@pytest.mark.parametrize("change", [{"strips": None}, {"ground_state": "unknown"}, {"strips": [{}]},
                                    {"ground": [[-3, 100], None, [3, 100]]}, {"match": "missing"},
                                    {"distance_m": None}])
def test_missing_is_not_zero(tmp_path, project, change):
    project["stations"][1].update(change)
    _, res = run(save(tmp_path / "missing.json", project), tmp_path)
    assert res["totals"][POST]["cut_m3"] is None
    assert res["totals"][POST]["summary"]["missing_rows"] == 1
    assert res["messages"]


def test_unverified_width_and_scope(tmp_path, project):
    project["diagnose_omission"] = True
    del project["stations"][0]["boundary"]
    _, res = run(save(tmp_path / "width.json", project), tmp_path)
    assert res["sections"][0]["width"]["issues"] and res["effects"] is None
    project["scope"] = "unknown"
    _, res = run(save(tmp_path / "scope.json", project), tmp_path)
    assert res["totals"][POST]["summary"]["delta"] is None
    assert res["intervals"][0][POST]["delta_m3"] is None


def test_link_preflight_keeps_rows_cells_and_signs(tmp_path, project):
    project.update(source_sha256="e"*64, material_class="soil")
    rows = []
    for i, row in enumerate(project["stations"], 1):
        row["source_row"] = i
        rows.append(dict(block=0, row=i, work_item="cut", material_class="soil", unit="m3",
                         area_cell=f"C{i}", distance_cell=f"B{i}", volume_cell=f"D{i}", sheet="합성",
                         area_value=row.pop("area_m2"), distance_m=row.pop("distance_m"), stored=row.pop("stored_m3"),
                         formula="=1+1", distance_formula=None, station_m=row["station_m"], face="single"))
    ledger = save(tmp_path / "ledger.json", dict(format="KPG-preflight-result/1",
                  source=dict(source_sha256="e"*64), project_sha256="f"*64, issue_count=1, rows=rows))
    p = save(tmp_path / "project.json", project)
    before = ledger.read_bytes()
    folder, res = run(p, tmp_path, ledger=ledger, reverse=True)
    assert ledger.read_bytes() == before
    leg, = json.loads((folder / "station_map.json").read_bytes())["intervals"]
    assert (leg["start_m"], leg["end_m"], leg["volume_cell"], leg["stored_m3"]) == (10, 0, "D2", 6)
    assert res["totals"][CLIP]["summary"]["delta"] == -6
    project["stations"][1]["stored_m3"] = 1
    with pytest.raises(ValueError, match="stored_m3"):
        run(save(p, project), tmp_path, ledger=ledger)
    project["source_sha256"] = "0"*64
    with pytest.raises(ValueError, match="지문"):
        run(save(p, project), tmp_path, ledger=ledger)


def test_previous_and_failed_inputs_never_overwrite(tmp_path, project):
    path = save(tmp_path / "project.json", project)
    folder, _ = run(path, tmp_path)
    previous = folder / "station_map.json"
    snapshot = previous.read_bytes()
    project.update(scenario_role="alternative", revision="R2", base_revision="R1", change_note="기존 폭 정정")
    project["stations"][1]["strips"][0]["end_m"] = 2
    revised, _ = run(save(path, project), tmp_path, previous=previous)
    assert snapshot == previous.read_bytes()
    new = json.loads((revised / "station_map.json").read_bytes())
    assert [s["stale"] for s in new["stations"]] == [False, True]
    project["demolition_policy"] = "none"
    with pytest.raises(ValueError):
        run(save(path, project), tmp_path, previous=previous)
    assert len(list(tmp_path.glob("design-reconcile-*"))) == 2
