"""설계판 재개, 입력 원값과 채택, 현재 단면 한정 복원 회귀 시험."""
import csv
import json

from openpyxl import load_workbook
import pytest

from kpg.design_road import run
from kpg.report import sha256
from kpg.road_mass import compute, reopen
from kpg.road_mass_example import standard
from kpg.road_link import same_section

pytestmark = pytest.mark.unit


def road(root, manual=(), legacy=False):
    t = standard()
    del t["slopes"]
    t.update(pavement=dict(total_m=0), plan_edges={}, subgrade_m=0)
    for side in ("left", "right"):
        t[side]["bands"] = [dict(kind="lane", width_m=3, slope_pct=0)]
    policy = dict(area_digits=1, converted_digits=2, factors=dict(
        soil=.9, ripping=1, blasting=1, embankment=1, subgrade=1))
    if not legacy:
        policy.update(soil_manual_digits=1)
    terrain = dict(xyz=[[-1, -10, 100], [21, -10, 100], [21, 10, 100], [-1, 10, 100]],
                   triangles=[[0, 1, 2], [0, 2, 3]])
    (root/"terrain.json").write_text(json.dumps(terrain), encoding="utf-8")
    data = dict(schema_version="KPG-road-mass/1", name="검산", alignment_id="본선",
                length_unit="m", horizontal_crs="합성", vertical_datum="합성", survey_half_m=6,
                ground_state="pre_demo", terrain=dict(kind="mesh", path="terrain.json"),
                alignment=dict(start_sta_m=0, station_interval_m=10, ips=[dict(e_m=x, n_m=0) for x in (0,20)]),
                profile=[dict(station_m=x, elevation_m=99) for x in (0,20)],
                template="T", templates={"T": t}, policy=policy,
                stations=[dict(station_m=x) for x in (0,10,20)],
                edits=[dict(station_m=x, face="single", manual_m2=dict(soil=v), note="검산")
                       for x, v in manual])
    path = root/"project.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    pytest.importorskip("qtawesome")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def dialog(path):
    from kpg.road_mass_dialog import MassDialog
    data = json.loads(path.read_bytes())
    result = compute(data, path.parent, {})
    result.update(project_sha256=sha256(path), input=dict(data, terrain=dict(data["terrain"],
                  sha256=sha256(path.parent/"terrain.json"))))
    d = MassDialog(None, path, path.parent, result)
    d.section.setCurrentIndex(1)
    return d


@pytest.mark.parametrize("value,area,total", [(4.24,4.2,102), (4.25,4.3,103), (4.26,4.3,103), (4.35,4.4,104)])
def test_soil_roundtrip(app, tmp_path, value, area, total):
    path = road(tmp_path)
    d = dialog(path)
    field = d.manual["soil"][2]
    field.setText(str(value))
    d.move(-1)
    assert d.index == 0 and field.text() == ""
    d.move(1)
    assert field.text() == f"{area:.2f}"
    d.note.setText("수동 검산")
    d.save()
    folder, result = run(d.saved, tmp_path)
    saved = reopen(folder)
    row = saved["sections"][1]
    assert row["manual_m2"]["soil"] == value and row["area_m2"]["soil"] == area
    assert [r["cut_m3"] for r in saved["sections"]] == [0, total/2, total/2]
    assert result["summaries"][0]["cut_m3"] == total
    assert saved["sections"][-1]["cumulative_m3"] == pytest.approx(total*.9)
    with (folder/"soil.csv").open(encoding="cp949") as f:
        assert list(csv.DictReader(f))[1]["soil_adopted_m2"] == f"{area:.6f}"
    xlsx = folder/"earthwork.xlsx"
    wb = load_workbook(xlsx, data_only=True)
    assert wb["단면적"]["E5"].value == value and wb["단면적"]["F5"].value == area
    assert wb["구간 토량"]["I6"].value == total/2
    wb.close()
    wb = load_workbook(xlsx)
    assert "ROUND(E5,1)" in wb["단면적"]["F5"].value
    wb.close()


@pytest.mark.parametrize("action,total,manual", [
    ("delete",60,0), ("zero",60,0), ("restore",120,None), ("untouched",120,None), ("cancel",103,4.3)])
def test_delete_and_restore(app, tmp_path, action, total, manual):
    path = road(tmp_path, () if action in ("untouched","zero") else [(10,4.3)])
    digest = sha256(path)
    d = dialog(path)
    field = d.manual["soil"][2]
    if action in ("delete","cancel","restore"):
        field.clear()
        assert field.text() == "" and "60.000" in d.info.text()
    if action == "zero":
        field.setText("0")
        d.note.setText("수동 0")
    if action == "restore":
        d.restore.click()
    if action == "cancel":
        d.reject()
        assert d.saved is None
        data = json.loads(path.read_bytes())
    else:
        data = d.changed()
    result = compute(data, tmp_path, {})
    assert result["sections"][1]["manual_m2"].get("soil") == manual
    assert result["summaries"][0]["cut_m3"] == total
    assert sha256(path) == digest


@pytest.mark.parametrize("end,expected,key", [(6,106,"Key_Return"), (5,101,"Key_Enter")])
def test_selected_only(app, tmp_path, end, expected, key):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    d = dialog(road(tmp_path, [(0,3.2), (10,4.3), (20,end)]))
    d.show()
    field = d.manual["soil"][2]
    field.setFocus()
    app.processEvents()
    QTest.keyClick(field, getattr(Qt, key), Qt.ShiftModifier)
    assert d.index == 1 and d.soil_edits == {1: None}
    d.save()
    folder, _ = run(d.saved, tmp_path)
    result = reopen(folder)
    assert [r["manual_m2"].get("soil") for r in result["sections"]] == [3.2,None,end]
    assert [r["cut_m3"] for r in result["sections"]] == [0,46,expected-46]
    assert result["summaries"][0]["cut_m3"] == expected


def test_legacy_copy_and_tamper(app, tmp_path):
    path = road(tmp_path, [(10,4.25)], legacy=True)
    folder, _ = run(path, tmp_path)
    before = {f:sha256(f) for f in folder.rglob("*") if f.is_file()}
    assert reopen(folder)["summaries"][0]["cut_m3"] == 102.5
    d = dialog(folder/"input/project.json")
    d.output = tmp_path
    d.convert.click()
    assert "103.000" in d.info.text()
    d.save()
    copy, _ = run(d.saved, tmp_path)
    assert reopen(copy)["summaries"][0]["cut_m3"] == 103
    assert before == {f:sha256(f) for f in folder.rglob("*") if f.is_file()}
    out = copy/"road.json"
    data = json.loads(out.read_bytes())
    data["sections"][1]["area_m2"]["soil"] = 20
    out.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="단면"):
        reopen(copy)


def test_recents_and_selection(app, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from kpg.desktop import Window
    from kpg import design_start_dialog
    settings = QSettings(str(tmp_path/"isolated.ini"), QSettings.IniFormat)
    photo = tmp_path/"기존.kpg"
    settings.setValue("recent", [str(photo)])
    w = Window(settings)
    home = w.design_home
    assert w.pages.currentWidget() is home
    home.remember(tmp_path/"old")
    home.remember(tmp_path/"same","본선")
    home.remember(tmp_path/"same")
    assert home.paths == [tmp_path/"same",tmp_path/"old"]
    opened = []
    monkeypatch.setattr(design_start_dialog, "launch", lambda owner, folder: opened.append(folder))
    home.latest.click()
    assert opened == [tmp_path/"same"] and w.session.recents == [photo]
    w.show_survey()
    assert w.pages.currentIndex() == 0
    w.show_design()
    assert not list(tmp_path.glob("*.kpg"))
    w.close()
    row = dict(station_m=10, axis_station_m=10, face="before", e_m=10, n_m=0, right_e=0, right_n=-1)
    assert same_section([row, dict(row,face="after")], dict(row,face="after")) == 1
    with pytest.raises(ValueError):
        same_section([row], dict(row,n_m=1))


def test_restore_then_manual_requires_correct_reason(app, tmp_path):
    d = dialog(road(tmp_path, [(10,4.3)]))
    d.restore.click()
    assert d.note.text() == "토사절토 자동값 복원"
    d.manual["soil"][2].setText("0")
    assert d.note.text() == "" and "60.000" in d.info.text()
    d.note.setText("시험 제외")
    d.manual["soil"][2].setText("4.25")
    assert d.changed()["edits"][0]["note"] == "시험 제외"


def test_series_keeps_original_and_uncommitted_precision(app, tmp_path):
    d = dialog(road(tmp_path, [(10,4.25)]))
    d.series.setChecked(True)
    d.item.setCurrentIndex(d.item.findData("soil"))
    field = d.manual["soil"][2]
    assert field.text() == "4.30" and d.pending == {}
    field.setText("4.26")
    d.move(-1)
    d.move(1)
    assert field.text() == "4.30" and d.pending == {1:4.26}
    d.note.setText("연속 입력")
    assert d.changed()["edits"][0]["manual_m2"]["soil"] == 4.26


def test_saved_design_to_quantities(tmp_path):
    from kpg import design_start as start
    from kpg.plan_base import BaseMap
    from kpg.road_mass import from_history
    a, b = start.example(tmp_path/"합성 지형")
    cfg = dict(name="단일 도로", crs="합성", datum="합성", interval=10, site=False,
               terrain=dict(kind="tin", max_edge_m=30, max_slope_deg=70),
               layer="", points=[[10, 10], [30, 10]], reverse=False, left=3, right=3,
               start_z=29, end_z=29, pavement=0, cross=0, margin=0)
    doc = start.create(tmp_path, BaseMap(a), start.read_surface(b), cfg)
    folder, _ = doc.save(doc.initial, tmp_path)
    before = {p: sha256(p) for p in folder.rglob("*") if p.is_file()}
    with pytest.raises(ValueError):
        from_history(folder, "0"*64)
    mass = from_history(folder, before[folder/"history.json"])
    result = reopen(mass)
    assert result["input"]["policy"]["soil_manual_digits"] == 1
    assert [r["station_m"] for r in result["sections"]] == [0, 10, 20]
    assert result["summaries"][0]["cut_m3"] == 120
    assert before == {p: sha256(p) for p in folder.rglob("*") if p.is_file()}
    assert not list(tmp_path.rglob("*.kpg"))
