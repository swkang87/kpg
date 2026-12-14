"""91~100차. 합성 현황 DXF에서 확인한 단면을 공종별 도서로 연결한다."""
from copy import deepcopy
import json
from shutil import copytree

import pytest

from designcore.road_materials import calculate_section
from kpg import design_road, mass_range, plan_mass, plan_sample, plan_task, road_mass, road_sheets
from kpg.design_task import _save
from kpg.report import sha256
from kpg.road_drawing_changes import _read

pytestmark = pytest.mark.unit


def make(tmp_path, side="left", **changes):
    plan_sample.sample(tmp_path)
    base, spec = plan_task.read(tmp_path/"plan.json")
    spec["section"] = dict(plan_sample.sample_section(), **changes)
    spec["width"]["side"] = side
    folder, _ = plan_task.publish(base, spec, tmp_path)
    return folder/"road.json"


@pytest.mark.parametrize("side,left,right,cut", [
    ("left", 4.5, 1.5, 131.509217327), ("both", 3, 3, 114.913059481), ("right", 1.5, 4.5, 107.564329263)])
def test_from_dxf(tmp_path, side, left, right, cut):
    source = make(tmp_path, side)
    transfer = plan_mass.prepare(source, sha256(source))
    assert len(transfer.checks) == 11
    assert transfer.project["survey_half_m"] == max(left, right)+4
    for i, row in enumerate(transfer.checks):
        assert (row["station_m"], row["left_m"], row["right_m"]) == (i*10, left, right)
        assert row["ground_m"] == pytest.approx(30+i*.04)
        assert row["profile_m"] == pytest.approx(30.15+i*.04)
        assert row["mass_cut_m2"] == pytest.approx(cut/100, abs=1e-8)
        assert row["mass_fill_m2"] == 0
        assert row["waste_m2"] == pytest.approx(.3)
    total, = transfer.result["summaries"]
    assert total["waste_m3"] == pytest.approx(30)
    assert total["cut_m3"] == pytest.approx(cut, abs=1e-6)
    if side == "left":
        # 70 m, 좌측 저면 30.43 - 0.35 - 4.5 × 0.02. 지반 30.28 + 0.012 x.
        assert transfer.checks[7]["left_toe_m"] == pytest.approx(-(4.5+.29)/.988)


@pytest.mark.parametrize("fixed", [False, True])
def test_fill_and_fixed_ends(tmp_path, fixed):
    t = plan_mass.prepare(make(tmp_path, start_z_m=31, end_z_m=31.4, fixed_edges=fixed))
    row = t.checks[0]
    assert row["mass_fill_m2"] > 0 and not row["mass_cut_m2"]
    assert (row["left_toe_m"] == -4.5) == fixed
    # 철거는 지반에 한 번만 반영한다.
    assert row["waste_m2"] == pytest.approx(.3)
    spec = t.project["templates"]["계획"]
    with pytest.raises(ValueError, match="중복 공제"):
        calculate_section([(-10, 30), (10, 30)], 31., spec, t.project["stations"][0], "post_demo")


def test_slope_limits_and_face(tmp_path):
    path = make(tmp_path)
    raw = json.loads(path.read_bytes())
    other = deepcopy(raw["templates"]["계획"])
    other["edges"]["left"]["slope"].update(cut_hv=2., max_width_m=2.)
    other["edges"]["right"]["slope"].update(cut_hv=.6)
    raw["templates"]["다음"] = other
    raw["changes"] = [dict(station_m=40, template="다음")]
    _save(path, raw)
    t = plan_mass.prepare(path)
    a, b = t.checks[4:6]
    assert (a["face"], b["face"]) == ("before", "after")
    assert b["mass_cut_m3"] == 0 and b["left_toe_m"] < a["left_toe_m"]
    assert b["right_toe_m"] < a["right_toe_m"]
    with pytest.raises(ValueError, match="조사 반폭"):
        road_mass.compute(dict(t.project, survey_half_m=4), path.parent, {})
    t.project["templates"]["다음"]["plan_edges"]["left"]["slope"]["max_width_m"] = .1
    with pytest.raises(ValueError, match="40 m after.*사면 미교차"):
        road_mass.compute(dict(t.project, survey_half_m=15), path.parent, {})


def test_no_silent_transfer(tmp_path):
    path = make(tmp_path)
    t = plan_mass.prepare(path)
    assert t.project["templates"]["계획"]["pavement"] == {"total_m":.35}
    with pytest.raises(ValueError, match="합계"):
        t.save(tmp_path, {"계획":[.1,.1,.1]})
    moved = deepcopy(t.result)
    moved["sections"][3]["right_e"] += .01
    with pytest.raises(ValueError, match="측선"):
        plan_mass.compare(t.original, moved)
    moved = deepcopy(t.result)
    moved["sections"][3]["cut_m3"] += .5
    moved["sections"][4]["cut_m3"] -= .5
    with pytest.raises(ValueError, match="수량 불일치"):
        plan_mass.compare(t.original, moved)
    path.write_bytes(path.read_bytes()+b" ")
    with pytest.raises(ValueError, match="원본"):
        t.save(tmp_path)
    assert not list(tmp_path.glob("plan-mass-*"))


def test_new_edition_relocated(tmp_path):
    path = make(tmp_path)
    before = {f: sha256(f) for f in path.parent.iterdir() if f.is_file()}
    t = plan_mass.prepare(path)
    project = t.save(tmp_path, {"계획":[.12,.13,.1]})
    assert (project.parent.parent/"plan-mass.csv").is_file()
    data = json.loads(project.read_bytes())
    _, result = design_road.run(project, tmp_path)
    folder, book = road_sheets.run(project, tmp_path)
    project2, review = mass_range.preview(data, result["sections"], result["summaries"][0],
        project.parent, {}, reference=4, start=4, end=5, values={"asphalt_m":.15}, reason="두께 조정")
    assert [i["kind"] for i in review["impacts"]][:3] == ["치수 변경", "치수 변경", "밖 연결"]
    assert review["after"]["waste_m3"] == pytest.approx(30)
    revised = tmp_path/"변경 사본"
    road_mass.snapshot(project2, project.parent, revised, {})
    out, changed = road_sheets.run(revised/"project.json", tmp_path, previous=folder/"road_sheets.json")
    assert changed["previous_revision"] == book["revision"]
    assert (out/"design-change.xlsx").is_file()
    for src, doc in ((folder, book), (out, changed)):
        dest = copytree(src, tmp_path/"재개방 도서"/src.name)
        assert _read(dest/"road_sheets.json", reopen=True)["revision"] == doc["revision"]
        _, fresh = design_road.run(dest/"input/project.json", tmp_path)
        assert fresh["summaries"][0]["cut_m3"] == pytest.approx(doc["cut_m3"])
    assert all(sha256(f) == digest for f, digest in before.items())
    base, spec = plan_task.read(path.parent/"plan.json")
    spec["axis"] = {"points":[[0, .5], [100, .5]]}
    moved, _ = plan_task.publish(base, spec, tmp_path)
    fresh = plan_mass.prepare(moved/"road.json")
    assert "edits" not in fresh.project
    _, shifted = road_sheets.run(fresh.save(tmp_path), tmp_path, previous=folder/"road_sheets.json")
    assert len(shifted["changes"]) == 11
    assert all("previous" not in row for row in shifted["stations"])
    assert all(row["delta_cut_m3"] is None for row in shifted["changes"])


def test_plan_dialog_transfer(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from kpg.plan_mass_dialog import PlanMassDialog
    from kpg.road_mass_dialog import MassDialog
    app = QApplication.instance() or QApplication([])
    t = plan_mass.prepare(make(tmp_path))
    dlg = PlanMassDialog(None, t)
    dlg.table.selectRow(7)
    assert "-4.8482" in dlg.position.text() and "90.000°" in dlg.position.text()
    dlg.entries["계획"][0].setText(".12")
    dlg.save()
    assert not dlg.saved
    dlg.entries["계획"][0].clear()
    dlg.save()
    assert dlg.saved
    folder, r = design_road.run(dlg.saved, tmp_path)
    editor = MassDialog(None, dlg.saved, tmp_path, r)
    assert "total_m" in editor.fields and "base_m" not in editor.fields
    bad = deepcopy(editor.data)
    bad["alignment"]["reverse"] = True
    original = editor.raw.toPlainText()
    editor.raw.setPlainText(json.dumps(bad))
    with pytest.raises(ValueError, match="측선"):
        editor.changed()
    editor.raw.setPlainText(original)
    editor.fields["total_m"].setText(".38")
    editor.note.setText("두께 검토")
    editor.save()
    assert editor.saved
    dlg.deleteLater()
    editor.deleteLater()
    app.processEvents()
