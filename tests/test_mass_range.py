"""81~85차 표준횡단 구간 적용과 원판·변경판 대조."""
from copy import deepcopy
import csv
import json

import pytest

from kpg import design_road, mass_range, road_sheets
from kpg.design_task import _save
from kpg.road_drawing_changes import _read
from kpg.road_mass_example import example

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def case(tmp_path_factory):
    root = tmp_path_factory.mktemp("구간 적용")
    path = example(root)
    data = json.loads(path.read_bytes())
    data["edits"] = [dict(station_m=40, face="after", manual_m2=dict(subgrade=0, soil=None), note="노상 수동 검산")]
    _save(path, data)
    _, result = design_road.run(path, root)
    return path, data, result


def test_range_golden(case):
    path, data, result = case
    rows, totals = result["sections"], result["summaries"][0]
    project, report = mass_range.preview(data, rows, totals, path.parent, {}, reference=5, start=5, end=6,
                                        values={"asphalt_m": .15}, reason="포장 변경")
    assert data == json.loads(path.read_bytes())
    assert project["stations"] == data["stations"]
    assert len(project["templates"]) == 3
    assert project["edits"][0]["template"] == project["edits"][1]["template"]
    assert project["edits"][0]["manual_m2"] == {"subgrade": 0, "soil": None}
    assert project["edits"][0]["note"] == "노상 수동 검산 / 포장 변경"
    assert project["templates"]["확폭"]["pavement"]["asphalt_m"] == .12
    assert report["before"]["cut_m3"] == 1250.10
    assert report["after"]["cut_m3"] == pytest.approx(1253)
    for key in ("waste_m3", "fill_m3", "subgrade", "ripping", "blasting"):
        assert report["before"][key] == report["after"][key]
    zero, middle, last, *tail = report["impacts"]
    assert zero["length_m"] == zero["after"]["cut_m3"] == zero["after"]["fill_m3"] == 0
    assert (middle["before"]["cut_m2"], middle["after"]["cut_m2"]) == (4.11, 4.4)
    assert (middle["before"]["cut_m3"], middle["after"]["cut_m3"]) == (20.55, 22.)
    assert (last["before"]["cut_m3"], last["after"]["cut_m3"]) == (72.5, 73.95)
    assert last["kind"] == "밖 연결" and last["before"]["area_m2"] == last["after"]["area_m2"]
    assert len(tail) == 4 and all(r["kind"] == "누계만" for r in tail)


def test_different_templates_and_conditions(case):
    _, data, result = case
    rows = result["sections"]
    values = {("right", 1, "width_m"): .9, ("left", 0, "slope_pct"): -1.75, "base_m": .21, "subgrade_m": 0}
    new, report = mass_range.revise(data, rows, 1, 1, 5, values, "폭원 조정")
    targets = report["targets"]
    assert targets[0]["deduction"] and targets[0]["structures"] == 1
    assert targets[-2]["new_template"] != targets[-1]["new_template"]
    for item in targets:
        template = new["templates"][item["new_template"]]
        expected = deepcopy(data["templates"][item["template"]])
        expected["right"]["bands"][1]["width_m"] = .9
        expected["left"]["bands"][0]["slope_pct"] = -1.75
        expected["pavement"]["base_m"] = .21
        expected["subgrade_m"] = 0
        assert template == expected


def test_missing_or_ambiguous_never_partial(case):
    path, original, result = case
    rows = result["sections"]
    data = deepcopy(original)
    values = {("right", 2, "width_m"): .8, "asphalt_m": .15}
    with pytest.raises(ValueError, match="40 직전 보류"):
        mass_range.revise(data, rows, 5, 4, 6, values, "확장 폭")
    assert data == json.loads(path.read_bytes())
    bands = data["templates"]["기본"]["right"]["bands"]
    bands.insert(0, deepcopy(bands[0]))
    with pytest.raises(ValueError, match="중복"):
        mass_range.revise(data, rows, 5, 4, 5, {("right", 0, "width_m"): 3.1}, "차도")
    project, _ = mass_range.revise(data, rows, 5, 4, 5, {("right", 1, "width_m"): .7}, "길어깨")
    template = project["templates"][project["edits"][-1]["template"]]
    assert [b["width_m"] for b in template["right"]["bands"]] == [3, 3, .7]


@pytest.mark.parametrize("start,end,values,note", [
    (5, 4, {"asphalt_m": .15}, "역순"), (-1, 1, {"asphalt_m": .15}, "범위"),
    (5, 6, {"asphalt_m": .15}, ""), (5, 6, {"asphalt_m": .12}, "동일"),
    (5, 6, {"asphalt_m": -.15}, "음수"), (5, 6, {("left", 0, "width_m"): 0}, "폭"),
    (5, 6, {("right", 1, "slope_pct"): float("nan")}, "경사"), (5, 6, {"base_m": float("inf")}, "기층"),
])
def test_invalid(case, start, end, values, note):
    _, data, result = case
    with pytest.raises(ValueError):
        mass_range.revise(data, result["sections"], 5, start, end, values, note)


def test_without_conversion(case):
    path, original, result = case
    data = deepcopy(original)
    data["policy"] = dict(area_digits=2, converted_digits=2)
    data["edits"][0]["note"] = "가"*128
    before = mass_range.road_mass.compute(data, path.parent, {})
    new, report = mass_range.preview(data, before["sections"], before["summaries"][0], path.parent, {},
                                    reference=5, start=5, end=6, values={"asphalt_m": .15}, reason="추가")
    assert len(report["impacts"]) == 3 and report["after"]["cumulative_m3"] is None
    assert new["edits"][0]["note"] == "가"*128 and report["reason"] == "추가"


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("qtawesome")
    qt = pytest.importorskip("PySide6.QtWidgets")
    return qt.QApplication.instance() or qt.QApplication([])


def wait_for_preview(dialog, app):
    dialog.calculate.click()
    assert dialog.job.wait(60000)
    app.processEvents()
    assert dialog.apply.isEnabled(), dialog.status.text()


def test_cancel_and_changed_source(case, app, tmp_path):
    from shutil import copytree
    from kpg.road_mass_dialog import MassDialog
    from kpg.mass_range_dialog import RangeDialog
    source, _, result = case
    path = copytree(source.parent, tmp_path/"사본")/source.name
    editor = MassDialog(None, path, tmp_path, result)
    editor.section.setCurrentIndex(5)
    editor.manual["soil"][2].setText("0")
    editor.edit_range()
    assert "수동 면적" in editor.info.text()
    editor.manual["soil"][2].clear()
    dialog = RangeDialog(editor)
    dialog.start.setCurrentIndex(4)
    dialog.reason.setText("두께")
    check, width = dialog.fields["right", 2, "width_m"]
    check.setChecked(True)
    width.setText(".7")
    assert "보류" in dialog.status.text() and not dialog.calculate.isEnabled()
    dialog.start.setCurrentIndex(5)
    wait_for_preview(dialog, app)
    width.setText(".8")
    assert not dialog.apply.isEnabled()
    dialog.reject()
    assert not editor.saved and not list(tmp_path.glob("road-edit-*"))
    dialog = RangeDialog(editor)
    dialog.reason.setText("두께")
    check, thickness = dialog.fields["asphalt_m"]
    check.setChecked(True)
    thickness.setText(".15")
    wait_for_preview(dialog, app)
    path.write_bytes(path.read_bytes()+b" ")
    dialog.apply.click()
    assert not editor.saved and not list(tmp_path.glob("road-edit-*"))
    dialog.reject()
    editor.reject()


def test_range_to_book(case, app, tmp_path, monkeypatch):
    from kpg.road_mass_dialog import MassDialog
    from kpg.mass_range_dialog import RangeDialog
    path, data, result = case
    editor = MassDialog(None, path, tmp_path, result)
    editor.section.setCurrentIndex(5)
    editor.fields["asphalt_m"].setText("0.15")
    editor.note.setText("구간 두께")

    def confirm(dialog):
        assert dialog.fields["asphalt_m"][0].isChecked()
        assert dialog.start.currentIndex() == 5
        dialog.end.setCurrentIndex(6)
        assert dialog.targets.item(0, 3).text() == "노상 0"
        assert dialog.targets.item(1, 3).text() == "자동"
        wait_for_preview(dialog, app)
        assert dialog.volumes.item(2, 1).text() == "밖 연결"
        dialog.save()
        return dialog.result()

    monkeypatch.setattr(RangeDialog, "exec", confirm)
    editor.edit_range()
    assert editor.saved and editor.saved_index == 5
    folder = editor.saved.parent.parent
    with (folder/"구간 전후 비교.csv").open(encoding="utf-8-sig") as stream:
        table = list(csv.DictReader(stream))
    assert any(r["위치"] == "노선" and r["항목"] == "절토 (㎥)" and r["차이"] == "2.9" for r in table)
    metadata = json.loads((folder/"range.json").read_bytes())
    assert metadata["start"] == "STA 40 직후" and metadata["end"] == "STA 50 일반"
    assert metadata["targets"][0]["previous_note"] == "노상 수동 검산"
    assert json.loads(path.read_bytes()) == data
    orig, _ = road_sheets.run(path, tmp_path)
    changed, _ = road_sheets.run(editor.saved, tmp_path, previous=orig/"road_sheets.json")
    a, b = [_read(f/"road_sheets.json", reopen=True) for f in (orig, changed)]
    assert a["stations"][4]["fill_m3"] == b["stations"][4]["fill_m3"] == pytest.approx(43.95)
    assert [(r["status"], r["sheet_label"]) for r in b["changes"]] == [
        ("변경", "STA 40 직후"), ("변경", "STA 50"), ("구간 영향", "STA 60")]
    assert a["stations"][7]["design"] == b["stations"][7]["design"]
