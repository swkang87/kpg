"""공종별 설계변경 계산서, 사용자 출력 양식과 선택 도면 실습."""
from copy import deepcopy

import pytest
from openpyxl import load_workbook

from kpg import design_road, road_sheets, mass_forms
from kpg.design_task import _save
from kpg.report import sha256
from kpg.road_drawing_changes import _read, _index
from kpg.road_mass_example import example

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def books(tmp_path_factory):
    root = tmp_path_factory.mktemp("도서 당초 변경")
    src = example(root)
    _, record = design_road.run(src, root)
    original, before = road_sheets.run(src, root)
    p = src.with_name("노상 변경.json")
    doc = deepcopy(record["input"])
    _save(p, dict(doc, edits=[dict(station_m=40, face="after", manual_m2={"subgrade":0}, note="노상 재검산")]))
    after, report = road_sheets.run(p, root, previous=original/"road_sheets.json")
    return original, before, after, report


def test_design_change_workbook(books):
    original, before, folder, report = books
    assert not (original/mass_forms.CHANGE_FILE).exists()
    assert _read(folder/"road_sheets.json")["comparison_file"] == mass_forms.CHANGE_FILE
    b = load_workbook(folder/mass_forms.CHANGE_FILE, data_only=True)
    assert len(b.sheetnames) == 7
    s = b["노상"]
    assert s["C9"].value == 1.66 and s["D9"].value == 0 and s["E9"].value == -1.66
    assert s["F9"].value == s["G9"].value == s["H9"].value == 0
    assert s["H10"].value == pytest.approx(-8.3)
    assert s["I9"].value == "노상 재검산"
    assert s["C9"].font.color.rgb == "FF000000" and s["D9"].font.color.rgb == "FFBC2533"
    assert b["증감 집계"]["D7"].value == pytest.approx(-8.3)
    assert b["증감 집계"]["D10"].value == pytest.approx(-8.3)
    assert b["누계 비교"]["D10"].value == pytest.approx(8.3)
    assert b["누계 비교"]["D15"].value == pytest.approx(8.3)


def test_unequal_spans_and_missing_factors(books, tmp_path):
    _, before, _, report = books
    current = deepcopy(report)
    current["stations"][6]["previous"]["cut_m3"] = None
    current["stations"][6]["delta_cumulative_m3"] = None
    current["stations"][6]["cumulative_m3"] = None
    current["stations"][7].pop("previous")
    p = tmp_path/"비교.xlsx"
    mass_forms.change_book(p, before, current, _index(before), _index(current))
    s = load_workbook(p, data_only=True)
    assert s["노상"]["H10"].value is None and s["노상"]["G10"].value == 0
    assert s["노상"]["B10"].value == "구간 변경"
    assert s["노상"]["B11"].value == "위치 변경"
    assert s["토사"]["E11"].value is None and s["토사"]["H11"].value is None
    assert s["누계 비교"]["D10"].value == "미검토"
    assert s["누계 비교"]["D11"].value is None


def test_change_book_reopen_guard(books, tmp_path):
    from shutil import copytree
    folder = copytree(books[2], tmp_path/"다른 위치")
    p = folder/"road_sheets.sha256"
    p.write_text("".join(line for line in p.read_text().splitlines(True) if mass_forms.CHANGE_FILE not in line))
    with pytest.raises(ValueError, match="설계변경"):
        _read(folder/"road_sheets.json", reopen=True)


def grouped():
    return dict(format=mass_forms.FORM, title="합성 집계", digits=1, groups=[
        dict(label="흙깎기", items=["soil","ripping","blasting"]),
        dict(label="흙쌓기", items=["subgrade","embankment"])])


@pytest.mark.parametrize("bad", [dict(digits=True),dict(digits=7),dict(title="=수식"),dict(groups=[]),
    dict(groups=[dict(label="중복",items=["soil","soil"])]),
    dict(groups=[dict(label="혼합",items=["soil","embankment"])]),
    dict(groups=[dict(label="절토",items=["soil"]),dict(label="토사",items=["soil"])]),
    dict(groups=[dict(label="기타",items=["unknown"])])])
def test_form_validation(bad):
    with pytest.raises(ValueError):
        mass_forms.validate(dict(grouped(), **bad))


def test_print_form_full_precision(books, tmp_path):
    folder, report = books[2:]
    _, result = design_road.run(folder/"input/project.json", tmp_path)
    target = tmp_path/"출력.xlsx"
    mass_forms.write_form(target, result, grouped(), report["revision"])
    values = load_workbook(target,data_only=True)
    assert values.sheetnames == ["토공량 집계표","측점별 계산서"]
    summary, table = values.worksheets
    assert summary["C4"].value == pytest.approx(result["summaries"][0]["cut_m3"])
    assert summary["C5"].value == pytest.approx(result["summaries"][0]["fill_m3"])
    assert summary["C5"].number_format.endswith(".0")
    assert table["A8"].value.endswith("직전") and table["A9"].value.endswith("직후")
    assert table["F10"].value == 0
    assert table["F5"].value == pytest.approx(result["sections"][1]["fill_m3"])
    assert load_workbook(target)["측점별 계산서"]["F16"].value == "=SUM(F4:F15)"


def test_form_gui(books, tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    pytest.importorskip("qtawesome")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from kpg.mass_form_dialog import FormDialog
    from kpg.road_mass_review import MassReview
    app = QApplication.instance() or QApplication([])
    out, result = design_road.run(books[2]/"input/project.json",tmp_path)
    v = MassReview(None, out, result)
    d = FormDialog(v)
    d.display(grouped())
    d.write(True)
    assert mass_forms.load_form(d.folder/"mass-form.json") == grouped()
    assert not (d.folder/"quantities.xlsx").exists()
    d.print.click()
    assert (d.folder/"quantities.xlsx").exists()
    previous = d.folder
    d.grid.item(1, 1).setCheckState(Qt.Checked)
    assert not d.print.isEnabled()
    d.write(False)
    assert d.folder == previous
    d.display(mass_forms.standard())
    v.source_file.write_text("{}", encoding="utf8")
    d.write(False)
    assert d.folder == previous and "바뀌" in d.status.text()
    d.close()
    v.close()
    app.processEvents()


def test_selected_drawing_no_false_intervals(books, tmp_path):
    from kpg import design_sheets, mass_selection
    from kpg.road_link import Edition
    import csv
    folder, data = books[2:]
    edition = Edition.capture(folder, data)
    old = sha256(folder/"sections/sheets.dxf")
    items = data["stations"]
    ids = [items[i]["sheet_id"] for i in (3, 5, 6, 9)]
    out, info = mass_selection.publish(edition, ids[::-1], tmp_path)
    assert info["id"] != data["section_id"] and info["cut_m3"] is info["fill_m3"] is None
    assert [r["source_id"] for r in info["selection"]["stations"]] == ids
    assert [r["length_m"] for r in info["sections"]] == [None,None,10,None]
    assert [r["face"] for r in info["sections"]] == ["single","after","single","single"]
    assert info["sections"][1]["ledger"]["manual_m2"]["subgrade"] == 0
    assert (out/"sheets.pdf").is_file() and (out/"sheet-001.png").is_file()
    with (out/"selection.csv").open(encoding="utf-8-sig") as f:
        assert [r["앞 구간"] for r in csv.DictReader(f)] == ["제외","제외","유지","제외"]
    _, checked = design_sheets.check(out/"sheets.json",out/"sheets.dxf",tmp_path)
    assert [r["interval_status"] for r in checked["rows"]] == ["start","start","same","start"]
    assert all(r["status"] == "same" for r in checked["rows"])
    assert sha256(folder/"sections/sheets.dxf") == old
    edition.read()


def test_interval_both_faces(books):
    from kpg.mass_selection import interval_ids, _subset
    items = books[3]["stations"]
    ids = interval_ids(items, 20)
    assert [n for n,r in enumerate(items) if r["sheet_id"] in ids] == [0,2,4,5,7,9,11]
    assert len(interval_ids(items, 0)) == len(items)
    with pytest.raises(ValueError, match="간격"):
        interval_ids(items, -1)
    for ids in ([], ["S0001","S0001"], ["S9999"]):
        with pytest.raises(ValueError, match="측점"):
            _subset([], items, ids)
