"""당초·변경 도서의 물리 측선 연결과 직원용 수량 대조."""
from copy import deepcopy
import json
from shutil import copytree

import pytest
from openpyxl import load_workbook

from kpg import design_road, mass_comparison as compare, mass_range, road_drawing_changes, road_sheets
from kpg.design_task import _save
from kpg.road_mass_example import example
from kpg.report import sha256
from kpg.sheet_compare import read_at

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    root = tmp_path_factory.mktemp("공종별 두 판")
    source = example(root)
    data = json.loads(source.read_bytes())
    data["edits"] = [dict(station_m=40, face="after", manual_m2={"subgrade":0}, note="노상 수동 검산")]
    _save(source, data)
    original, _ = road_sheets.run(source, root)
    _, first = design_road.run(source, root)
    revised, _ = mass_range.revise(data, first["sections"], 5, 5, 6, {"asphalt_m":.15}, "설계 포장 변경")
    path = source.with_name("변경.json")
    _save(path, revised)
    folder, _ = road_sheets.run(path, root, previous=original/"road_sheets.json")
    return original, folder, road_drawing_changes._read(folder/"road_sheets.json", reopen=True)


def test_faces_and_manual_zero(pair):
    _, _, report = pair
    before, r = report["stations"][4:6]
    assert before["fill_m3"] == pytest.approx(43.95)
    past = r["previous"]["ledger"]
    assert past["manual_m2"] == {"subgrade":0} and past["note"] == "노상 수동 검산"
    assert list(compare.materials(r))[3][2:5] == ("1.66 → 1.38", "0", "0")
    assert "수동 0㎡" in compare.findings(r, before)[0]
    assert "0 m" in compare.findings(r, before)[-1]
    assert r["previous"]["cut_m3"] == r["length_m"] == 0
    assert before["previous"]["ledger"]["manual_m2"] == {}


def test_formation_ends_and_vertical_wall(pair):
    line, ground, stripped = compare.traces(pair[2]["stations"][6])
    assert not ground.changed and not stripped.changed
    assert read_at(line, 0).delta == pytest.approx(-.03)
    edge = read_at(line, -4.89)
    assert edge.original == () and edge.edited and edge.delta is None
    wall = read_at(line, -4.2)
    assert wall.original == pytest.approx((99.225, 99.525))
    assert wall.edited == pytest.approx((99.195, 99.495))
    assert wall.delta is None and "단차" in wall.difference()


def test_shared_end_item_and_route(pair):
    _, folder, report = pair
    rows = report["stations"]
    a,b = rows[6:8]
    assert a["ledger"]["raw_m2"]["soil"] == pytest.approx(4.402325)
    assert "반올림" in compare.findings(a,rows[5])[0]
    assert list(compare.materials(a))[0][4:] == ("4.11 → 4.4", "20.55 → 22")
    assert not compare.traces(b)[0].changed
    assert "앞 단면 STA 50" in compare.findings(b,a)[0]
    assert list(compare.materials(b))[0][-1] == "69.7 → 71.15"
    assert list(compare.quantities(b,a))[:3] == [
        ("앞 단면 절토 ㎡",4.11,4.4), ("이 단면 절토 ㎡",10.39,10.39), ("앞 구간 절토 ㎥",72.5,73.95)]
    assert any("누계 차이" in s for s in compare.findings(rows[-1], rows[-2]))
    assert rows[-1]["delta_cumulative_m3"] == pytest.approx(2.67)
    assert report["cut_m3"] == pytest.approx(1253)
    with (folder/"design-change.xlsx").open("rb") as stream:
        book = load_workbook(stream, data_only=True)
        assert book["토사"]["H11"].value == pytest.approx(1.45)
        assert book["노상"]["B9"].value == "당초* 변경*"
        book.close()


def test_old_book_no_fabricated_materials(pair):
    r = deepcopy(pair[2]["stations"][5])
    for key in ("ground","stripped","ledger","events"):
        r["previous"].pop(key, None)
    assert [t.role for t in compare.traces(r)] == ["design"]
    assert list(compare.materials(r))[3][3] == "미확인 → 0"
    assert "미확인" in compare.findings(r,None)[0]
    assert compare.structures(r["previous"]) == "미확인"


@pytest.mark.parametrize("changed", ["direction", "e_m", "axis_station_m"])
def test_different_line_or_adjacent_interval(pair, changed):
    original, _, report = pair
    doc = deepcopy(report)
    for r in doc["stations"]:
        r.pop("previous",None)
        r["delta_cumulative_m3"] = r["previous_cumulative_m3"] = None
    here, end = doc["stations"][5:7]
    here[changed] = [1,0] if changed == "direction" else here[changed]+1
    diff = road_drawing_changes.compare(original/"road_sheets.json", doc)
    assert "previous" not in here and not compare.traces(here)
    assert here["delta_cumulative_m3"] is None
    assert end["previous"]["cut_m3"] is None
    assert "volume_m3" not in end["previous"]["ledger"]
    assert next(r for r in diff if r["sheet_id"]==end["sheet_id"])["delta_cut_m3"] is None
    assert list(compare.quantities(end,here))[0][1] is None
    assert "불일치" in " ".join(compare.findings(end,here))


def test_deduction_and_style(pair):
    doc = pair[2]
    r = deepcopy(doc["stations"][1])
    r["ledger"]["deducted"] = None
    assert any("공제" in m for m in compare.findings(r,doc["stations"][0]))
    other = doc["stations"][6]
    assert "좌 U형" in compare.structures(other)
    assert ("토공선","횡단_토공 · 0.35 mm","횡단_토공 · 0.35 mm") in list(compare.style_rows(doc, other))


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("qtawesome")
    qt = pytest.importorskip("PySide6.QtWidgets")
    return qt.QApplication.instance() or qt.QApplication([])


def open_pair(pair, tmp_path):
    from kpg.road_link import Edition
    from kpg.road_mass_review import MassReview
    from kpg.road_sheets_dialog import RoadSheetsDialog

    folder = copytree(pair[1], tmp_path/"옮긴 판")
    ed = Edition.capture(folder,pair[2])
    result, record = design_road.run(folder/"input/project.json", tmp_path)
    view = MassReview(None,result,record,record["sections"][5],ed,query="40")
    book = RoadSheetsDialog(view)
    book.connect_editor(view)
    book.filter.setCurrentIndex(1)
    book.compare.click()
    return view,book,book.comparison


def test_selection_tabs_and_return(pair, tmp_path, app, monkeypatch):
    from kpg.road_sheets_dialog import RoadSheetsDialog
    view,book,panel = open_pair(pair,tmp_path)
    assert panel.current == "S0006" and panel.chart.plot.reading.delta == pytest.approx(-.03)
    panel.pick.click()
    book.table.selectRow(1)
    assert panel.current == "S0007" and book.page.currentData()=="sheet-004"
    panel.chart.inspect(-4.2)
    assert panel.chart.plot.reading.delta is None
    panel.pick.click()
    book.tabs.setCurrentIndex(0)
    assert not book.compare.isChecked() and book.viewer.currentWidget()==book.preview
    book.compare.click()
    assert book.tabs.currentIndex()==2 and panel.chart.plot.reading.offset == -4.2
    book.table.selectRow(2)
    assert "앞 단면" in panel.status.text()
    book.reopen(book.folder)
    assert not panel.marked and not book.compare.isChecked()
    def back(dialog):
        dialog.filter.setCurrentIndex(1)
        dialog.table.selectRow(2)
        dialog.ledger.click()
    monkeypatch.setattr(RoadSheetsDialog,"exec",back)
    view.open_book()
    assert view.index == 7 and view.find.text()=="40" and not view.table.isRowHidden(7)


def test_three_pages_and_guard(pair, tmp_path, app):
    from kpg.mass_compare_page import publish
    from pypdf import PdfReader

    view, book, panel = open_pair(pair,tmp_path)
    inputs = {p:sha256(p) for folder in (pair[0],book.folder) for p in folder.rglob("*") if p.is_file()}
    for index in [2,1,0]:
        book.table.selectRow(index)
        panel.pick.click()
    panel.collect()
    assert list(panel.marked) == ["S0008","S0007","S0006"]
    out,count = publish(tmp_path, view, book.edition, panel.marked)
    doc = PdfReader(out/"review.pdf")
    assert count == len(doc.pages) == 3
    assert sorted(f.stem for f in out.glob("*.png")) == ["S0006","S0007","S0008"]
    # Qt 글꼴마다 PDF의 단어 간격을 탭이나 제어문자로 추출한다. 장별 단면 번호와
    # 해당 단면 고유의 수량으로 확인하고 앞 단면 이름이 섞여도 통과하지 않게 한다.
    for page, key, value in zip(doc.pages, ("S0006", "S0007", "S0008"),
                                ("1.377314", "4.402325", "73.95"), strict=True):
        text = page.extract_text()
        assert key in text and value in text
    assert "-0.030000" in doc.pages[0].extract_text()
    assert all(sha256(p)==h for p,h in inputs.items())
    with pytest.raises(ValueError):
        publish(tmp_path, view, book.edition, {"S0007":("없는 선",0)})
    with pytest.raises(ValueError):
        publish(book.folder, view, book.edition, panel.marked)
    (book.folder/"earthwork.xlsx").write_bytes(b"edited")
    with pytest.raises(ValueError, match="지문"):
        publish(tmp_path, view, book.edition, panel.marked)
    assert list(tmp_path.glob("comparison-*")) == [out]


def test_template_copy_and_next_revision(pair, tmp_path, app):
    from kpg.mass_compare_panel import SectionStyle
    view, book, panel = open_pair(pair,tmp_path)
    dialog = SectionStyle(book,book.report["section_style"])
    dialog.fields["text_mm"].setText("5")
    with pytest.raises(ValueError):
        dialog.values()
    dialog.fields["text_mm"].setText("2.6")
    dialog.layers["design","lineweight"].setText("50")
    dialog.save()
    assert dialog.path.is_file() and book.report["section_style"]["text_mm"] == 2.5
    new, report = road_sheets.run(view.source_file,tmp_path,previous=book.edition.path,section_template=dialog.path)
    assert report["section_style"]["text_mm"] == 2.6
    assert report["previous_style"]["layers"]["design"]["lineweight"] == 35
    assert report["section_style"]["layers"]["design"]["lineweight"] == 50
    assert all("previous" not in row["previous"] for row in report["stations"])
    assert report["cut_m3"] == pair[2]["cut_m3"]
    assert road_drawing_changes._read(new/"road_sheets.json",reopen=True)["revision"] == report["revision"]
