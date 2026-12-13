"""직원용 새 설계, 원표 후보와 차이 이동. 공개 합성 자료만 쓴다."""
from copy import deepcopy
from pathlib import Path
from shutil import copytree
from time import monotonic, sleep

import ezdxf
import pytest

from kpg import design_start as start, design_history, site_profile, trial_sections
from kpg.plan_base import BaseMap
from kpg.report import sha256


pytestmark = pytest.mark.unit


@pytest.fixture
def example(tmp_path):
    a, b = start.example(tmp_path/"합성 현황")
    base, terrain = BaseMap(a), start.read_surface(b)
    _, vertices = next(start.boundaries(base))
    return base, terrain, dict(
        name="단지 2,400 ㎡", crs="임의 직교좌표", datum="합성 표고", interval=10,
        terrain=dict(kind="tin", max_edge_m=30, max_slope_deg=70),
        site=True, blocks=[dict(id="북측", elevation_m=29.5, boundary=vertices)],
        points=[], direction="east", margin=0)


def test_employee_output_and_move(tmp_path, example):
    base, terrain, cfg = example
    doc = start.create(tmp_path, base, terrain, cfg)
    assert len(doc.baseline["rows"]) == 7 and doc.baseline["cut_m3"] == 1200
    state = deepcopy(doc.initial)
    state.project["blocks"][0]["elevation_m"] = 30.25
    folder, report = doc.save(state, doc.source.parent, note="계획고 수정")
    assert report["cut_m3"]["after"] == 0 and report["fill_m3"]["after"] == 600
    out = folder/"output"
    for file in ("site.dxf", "site.png", "site_profile.csv", "site_profile.png", "ledger.xlsx"):
        assert (out/file).stat().st_size
    drawing = ezdxf.readfile(out/"site_profile.dxf")
    assert len(drawing.modelspace().query("LWPOLYLINE")) == 2
    assert not drawing.audit().errors
    assert sha256(base.path) == base.digest and sha256(terrain.path) == terrain.digest
    moved = copytree(folder, tmp_path/"새 컴퓨터 한글 경로")
    assert design_history.open_folder(moved)[2]["fill_m3"] == 600
    extra = moved/"임시 사본.csv"
    extra.touch()
    with pytest.raises(ValueError, match="목록 외"):
        design_history.open_folder(moved)
    extra.unlink()
    src = moved/"input"/"terrain.csv"
    src.write_text("changed")
    with pytest.raises(ValueError, match="지문"):
        design_history.open_folder(moved)
    src.unlink()
    with pytest.raises(ValueError, match="누락"):
        design_history.open_folder(moved)


@pytest.mark.parametrize("direction", ["north", "draw"])
def test_profile_along_axis(tmp_path, example, direction):
    base, terrain, cfg = example
    cfg.update(direction=direction, points=[[50, 50], [50, 10]])
    cfg["blocks"][0].update(grade_n_pct=1)
    doc = start.create(tmp_path, base, terrain, cfg)
    data = doc.initial.project
    rows = site_profile.profile(data["axis"], data["blocks"][0], doc.terrain)
    assert rows[0]["station_m"] == pytest.approx(0)
    assert rows[-1]["station_m"] == pytest.approx(40)
    assert rows[0]["e_m"] == 50
    assert rows[0]["design_m"] == pytest.approx(29.5 if direction == "north" else 29.9)
    assert all(r["ground_m"] == pytest.approx(30) for r in rows)
    assert doc.baseline["cut_m3"] == pytest.approx(720)


@pytest.mark.parametrize("layer,reverse", [("도로 중심선", True), ("", False)])
def test_dxf_and_manual_road(tmp_path, example, layer, reverse):
    base, terrain, cfg = example
    cfg.update(site=False, layer=layer, points=[[0, 0], [100, 0]], reverse=reverse, left=3, right=3,
               start_z=30, end_z=30, pavement=.25, cross=0,
               removal=dict(left_m=1.5, right_m=1.5, depth_m=.1))
    doc = start.create(tmp_path, base, terrain, cfg)
    assert doc.baseline["sections"][0]["e_m"] == (100 if reverse else 0)
    assert doc.baseline["cut_m3"] == pytest.approx(120)
    folder, _ = doc.save(doc.initial, tmp_path)
    assert (folder/"output"/"road.dxf").is_file()
    assert design_history.open_folder(folder)[2]["cut_m3"] == pytest.approx(120)


def test_dxf_lines_and_curve_skip(tmp_path, example):
    base, terrain, cfg = example
    f = tmp_path/"지형선.dxf"
    drawing = ezdxf.new("R2010", units=ezdxf.units.M)
    model = drawing.modelspace()
    for y in range(0, 61, 10):
        model.add_line((0,y,30), (100,y,30), dxfattribs={"layer": "지반"})
    model.add_lwpolyline([(0,0,.2), (20,0,0), (20,30,0), (0,30,0)], format="xyb", close=True)
    drawing.saveas(f)
    assert not list(start.boundaries(BaseMap(f)))
    surface = start.read_surface(f)
    assert surface.layers == ("지반",)
    cfg.update(terrain=dict(kind="lines", layer="지반", max_gap_m=15))
    doc = start.create(tmp_path, base, surface, cfg)
    assert doc.baseline["cut_m3"] == pytest.approx(1200)


def test_tin_input(tmp_path, example):
    from kpg import tin, terrain_link
    base, source, cfg = example
    out = tmp_path/"삼각망"
    out.mkdir()
    tin.build(source.path, out, datum="합성", max_edge=30)
    surface = start.read_surface(out/terrain_link.FILE)
    assert surface.crs and surface.datum == "합성"
    cfg.update(crs=surface.crs, datum=surface.datum, terrain=dict(
        kind="tin_link", stage="pre_demo", reviewer="시험", reason="현황 지형"))
    assert start.create(tmp_path, base, surface, cfg).baseline["cut_m3"] == 1200


def test_changed_source_does_not_leave_draft(tmp_path, example):
    base, surface, cfg = example
    surface.path.write_text("modified")
    with pytest.raises(ValueError, match="변경"):
        start.create(tmp_path, base, surface, cfg)
    assert not list(tmp_path.glob("단지 설계 *"))


def test_same_area_different_shape():
    info = dict(horizontal_crs="합성", vertical_datum="임의", length_unit="m")
    row = dict(station_m=0, face="single", e_m=0, n_m=0, right_e=0, right_n=-1, design=[[-3,30], [3,30]])
    ref = dict(info, sections=[dict(row, line="북측", ground=[[-3,30.2],[3,30.2]])])
    data = dict(input=info, rows=[dict(row, block_id="북측", ground=[[-3,30.4],[0,30.4],[0,30],[3,30]])])
    limits = dict(endpoint_m=.001, direction_deg=.001, height_m=.01, step_m=.01, area_m2=.01)
    s, = trial_sections.compare(data, ref, limits)
    assert s["delta_cut_m2"] == pytest.approx(0)
    assert s["ground"]["max_abs_dz_m"] == pytest.approx(.2) and s["holds"]


@pytest.fixture
def app():
    widgets = pytest.importorskip("PySide6.QtWidgets")
    pytest.importorskip("qtawesome")
    return widgets.QApplication.instance() or widgets.QApplication([])


def wait(app, view):
    limit = monotonic()+60
    while view.job or hasattr(view, "timer") and view.timer.isActive():
        app.processEvents()
        sleep(.01)
        assert monotonic() < limit
    app.processEvents()


def test_staff_flow_from_screen_only(app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from kpg.design_start_dialog import StartDialog
    from kpg.design_editor import DesignEditor
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    ui = StartDialog()
    ui.show()
    ui.sample.click()
    wait(app, ui)
    assert not ui.grab().isNull()
    ui.canvas.picked.emit([50, 30])
    assert not ui.chosen
    ui.canvas.picked.emit([50, 30])
    assert len(ui.chosen) == 1
    ui.run.click()
    wait(app, ui)
    assert ui.document is not None, ui.status.text()
    edit = DesignEditor()
    edit._mount(ui.document)
    edit.quick_output = ui.document.source.parent
    edit.quick_start = ui.started, monotonic()
    edit.show()
    assert edit.profile_button.isVisible()
    field = edit.form.fields["elevation_m"]
    field.setText("30.25")
    field.editingFinished.emit()
    wait(app, edit)
    assert edit.record["fill_m3"] == pytest.approx(600)
    edit.note.setText("첫 작업")
    edit.save.click()
    wait(app, edit)
    assert edit.saved_folder and edit.ledger_button.isEnabled() and edit.drawing.isEnabled(), edit.notice.text()
    assert "첫 작업" in (edit.saved_folder/"output"/"work_time.csv").read_text(encoding="utf-8-sig")
    edit.close()
    ui.close()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(edit.saved_folder))
    reopen = StartDialog()
    reopen.resume.click()
    wait(app, reopen)
    assert reopen.restored and reopen.restored[1][2]["fill_m3"] == pytest.approx(600)
    reopen.close()


def test_prior_candidates_and_jump(app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from kpg.site_intake_dialog import SiteIntakeDialog, matching_rows, _row_key
    from kpg.site_example import rehearse
    folder, report = rehearse(tmp_path)
    row = report["rows"][1]
    moved = dict(row, source_cell="수량!G4")
    assert matching_rows([row])[_row_key(moved)][0] == "수량!G3"
    for field, other in (("alignment_id","남측"), ("face","before"), ("item","fill")):
        assert _row_key(dict(moved, **{field:other})) not in matching_rows([row])
    assert matching_rows([row,moved])[_row_key(row)] is None
    report["rows"][1]["source_cell"] = "수량!G4"
    report["rows"][1]["delta_m3"] = -5
    changed = report["rows"][3]
    section = next(s for s in report["sections"] if (s["line"],s["station_m"],s["face"]) == _row_key(changed)[:3])
    section["ground"]["max_abs_dz_m"] = .2
    dlg = SiteIntakeDialog()
    dlg.load(report)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(folder))
    dlg.prior_button.click()
    dlg.big_volume.click()
    assert "G3" in dlg.prior_text.text() and "G4" in dlg.prior_text.text()
    dlg.big_height.click()
    assert dlg.panels[1][2].section["station_m"] == changed["station_m"]
    dlg.close()
