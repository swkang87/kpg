"""RP 설명서의 단면 이동·한 항목 입력과 KPG의 도서 복귀를 같은 측점에서 시험한다."""
from copy import deepcopy
from pathlib import Path
from shutil import copytree

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kpg import design_road, design_sheets, road_navigation, road_sheets
from kpg.design_road_dialog import RoadDialog
from kpg.report import sha256
from kpg.road_link import Edition
from kpg.road_mass_dialog import MassDialog
from kpg.road_mass_example import example
from kpg.road_mass_review import MassReview
from kpg.road_sheets_dialog import RoadSheetsDialog
from kpg.sheet_dialog import SheetDialog

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def case(tmp_path_factory):
    root = tmp_path_factory.mktemp("도로 이어 작업")
    folder, result = design_road.run(example(root), root)
    book, report = road_sheets.run(folder/"input/project.json", root)
    return folder, result, book, report


@pytest.fixture
def view(case, tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path/"사용자 설정.ini"), QSettings.IniFormat)
    monkeypatch.setattr(road_navigation, "_settings", lambda: settings)
    folder, result, book, report = case
    v = MassReview(None, folder, result, result["sections"][4], Edition.capture(book, report))
    v.show()
    app.processEvents()
    yield v
    v.close()
    v.deleteLater()
    app.processEvents()


def test_search_navigate_and_cancel(view, monkeypatch):
    review = view
    review.find.setText("40m")
    assert [i for i in range(12) if not review.table.isRowHidden(i)] == [4, 5]
    QTest.keyClick(review.find, Qt.Key_PageDown)
    assert review.index == 5
    QTest.keyClick(review.table, Qt.Key_PageDown)
    assert review.index == 5
    QTest.keyClick(review.table, Qt.Key_PageUp)
    assert review.index == 4
    review.find.setText("STA 40.0 직후")
    assert review.index == 5 and review.table.isRowHidden(4)
    visits = []
    def open_same(book):
        visits.append((book._station()["face"], book.tabs.currentIndex(), book.page.currentData()))
        return QTest.keyClick(book.table, Qt.Key_Return)
    def cancel(dialog):
        assert dialog.section.currentIndex() == 5
        QTest.keyClick(dialog.manual["subgrade"][2], Qt.Key_Escape)
        return dialog.result()
    monkeypatch.setattr(RoadSheetsDialog, "exec", open_same)
    monkeypatch.setattr(MassDialog, "exec", cancel)
    QTest.keyClick(review.find, Qt.Key_Return)
    review.drawings.click()
    QTest.keyClick(review.table, Qt.Key_Enter)
    assert visits == [("after", 2, "sheet-003")]*3
    assert review.index == 5 and review.find.text() == "STA 40.0 직후" and not review.saved
    review.find.setText("999")
    assert not review.edit_button.isEnabled() and not review.table.currentIndex().isValid()
    assert not review.chart.lines and not review.details.model().rows
    QTest.keyClick(review.find, Qt.Key_Return)
    with pytest.raises(ValueError, match="표시된 단면"):
        review.editor()
    assert len(visits) == 3
    review.find.clear()
    assert review.index == 5 and review.chart.lines


def test_korean_input_and_plain_enter(view):
    field = view.find
    field.setText("40")
    QApplication.sendEvent(field, QInputMethodEvent("직", []))
    calls = []
    field.advance.connect(lambda: calls.append(True))
    QTest.keyClick(field, Qt.Key_Return)
    QTest.keyClick(field, Qt.Key_Escape)
    assert not calls and view.isVisible()
    end = QInputMethodEvent()
    end.setCommitString(" 직후")
    QApplication.sendEvent(field, end)
    assert view.index == 5
    dialog = view.editor()
    dialog.show()
    edit = dialog.manual["subgrade"][2]
    edit.setText("0")
    dialog.note.setText("공종 확인")
    for w in (edit, dialog.note):
        QTest.keyClick(w, Qt.Key_Return)
        assert dialog.isVisible() and dialog.saved is None
    QTest.keyClick(edit, Qt.Key_Escape)
    assert not dialog.isVisible() and not dialog.saved


def series(dialog, key="subgrade"):
    dialog.show()
    dialog.series.setChecked(True)
    dialog.item.setCurrentIndex(dialog.item.findData(key))
    field = dialog.manual[key][2]
    assert dialog.series.isChecked() and field.isEnabled()
    return field


def test_one_item_return_zero_and_restore(view, tmp_path):
    initial = sha256(view.source_file)
    original = deepcopy(view.record["sections"])
    dialog = view.editor()
    field = series(dialog)
    QTest.keyClick(field, Qt.Key_Return)
    assert dialog.index == 5 and not dialog.pending
    QTest.keyClicks(field, "0")
    QTest.keyClick(field, Qt.Key_Enter)
    assert dialog.index == 6 and dialog.pending == {5: 0} and dialog.saved is None
    assert not dialog.item.isEnabled() and not dialog.series.isEnabled()
    QTest.keyClick(field, Qt.Key_PageUp)
    assert dialog.index == 5 and float(field.text()) == 0
    QTest.keyClick(field, Qt.Key_PageDown)
    dialog.save()
    assert not dialog.saved and "사유" in dialog.info.text()
    dialog.note.setText("노상 검산")
    dialog.save()
    assert dialog.saved and dialog.saved_index == 5
    folder, result = design_road.run(dialog.saved, tmp_path)
    assert result["sections"][5]["manual_m2"] == {"subgrade": 0}
    assert result["sections"][:5] == original[:5]
    assert result["summaries"][0]["fill_m3"] == pytest.approx(view.record["summaries"][0]["fill_m3"]-8.30)
    second = MassReview(None, folder, result, original[5], view.edition, "40 직후")
    assert second.index == 5 and second.find.text() == "40 직후"
    reset = second.editor()
    field = series(reset)
    field.clear()
    QTest.keyClick(field, Qt.Key_Return)
    assert reset.pending == {5: None}
    reset.note.setText("복원")
    reset.save()
    _, restored = design_road.run(reset.saved, tmp_path)
    assert restored["summaries"] == view.record["summaries"]
    assert sha256(view.source_file) == initial and view.record["sections"] == original
    second.close()


def test_multiple_rows_keep_other_items_and_faces(view, tmp_path):
    first = view.editor()
    first.manual["soil"][2].setText("2.5")
    first.note.setText("토사 조정")
    first.save()
    folder, result = design_road.run(first.saved, tmp_path)
    dialog = MassDialog(None, folder/"input/project.json", tmp_path, dict(
        result, project_sha256=sha256(folder/"input/project.json")))
    dialog.section.setCurrentIndex(4)
    field = series(dialog)
    for i, n in enumerate(["1", "2", "0"], 4):
        field.setText(n)
        QTest.keyClick(field, Qt.Key_Return)
        assert dialog.index == i+1 and not dialog.saved
    assert dialog.pending == {4: 1, 5: 2, 6: 0}
    dialog.note.setText("세 단면 대조")
    dialog.save()
    _, data = design_road.run(dialog.saved, tmp_path)
    rows = data["sections"]
    assert rows[4]["manual_m2"] == {"soil": 2.5, "subgrade": 1}
    assert [r["area_m2"]["subgrade"] for r in rows[4:7]] == [1., 2., 0.]
    assert rows[5]["length_m"] == 0 and rows[5]["volume_m3"]["subgrade"] == 0
    assert rows[6]["volume_m3"]["subgrade"] == 10.
    assert all(r["note"] == "세 단면 대조" for r in rows[4:7])


@pytest.mark.parametrize("bad", ["-1", "nan", "inf", "수량"])
def test_series_invalid_or_cancel(view, bad):
    d = view.editor()
    field = series(d)
    field.setText(bad)
    QTest.keyClick(field, Qt.Key_Return)
    assert d.index == 4 and d.section.currentIndex() == 4
    d.note.setText("유효하지 않은 값")
    d.save()
    assert not d.saved and d.isVisible()
    field.clear()
    d.section.setCurrentIndex(11)
    field.setText("4")
    QTest.keyClick(field, Qt.Key_Return)
    assert d.index == 11 and d.pending == {11: 4} and not d.saved
    QTest.keyClick(field, Qt.Key_Escape)
    assert not d.saved and not d.isVisible()


def test_moved_edition_same_workstation(view, case, tmp_path, monkeypatch):
    _, _, book, report = case
    view.find.setText("직후")
    assert view.index == 5
    view.remember_selection()
    target = copytree(book, tmp_path/"다음 날"/"한글 공백")
    w = RoadDialog()
    got = []
    monkeypatch.setattr(w, "start", lambda **kw: got.append(kw))
    w.resume_book(target)
    assert Path(w.project.text()) == target/"input/project.json"
    assert got[0]["station"]["face"] == "after" and got[0]["station"]["station_m"] == 40
    edition = got[0]["edition"]
    assert road_navigation.recalled(Edition(edition.path, "0"*64, edition.source), report) is None
    w.close()


def test_book_and_cad_filter_keep_station(view, tmp_path):
    book = RoadSheetsDialog(view)
    book.connect_editor(view)
    QTest.keyClick(book.table, Qt.Key_PageDown)
    station = book._station()
    assert station["face"] == "after"
    book.filter.setCurrentIndex(1)
    with pytest.raises(ValueError):
        book._station()
    book.filter.setCurrentIndex(0)
    assert book._station()["face"] == "after"
    audit = SheetDialog(book)
    audit.connect_book(book, station)
    audit.results[1] = design_sheets.check(audit.original, audit.original.with_suffix(".dxf"), tmp_path)
    audit._display()
    QTest.keyClick(audit.table, Qt.Key_PageDown)
    audit.filter.setCurrentIndex(1)
    assert not audit.table.currentIndex().isValid()
    audit.filter.setCurrentIndex(0)
    QTest.keyClick(audit.table, Qt.Key_Return)
    assert audit.return_station["station_m"] == 50
    audit.close()
    book.close()


def test_loss_of_filter_match_never_edits_another_row(case, view, tmp_path):
    dialog = view.editor()
    field = series(dialog)
    field.setText("0")
    assert "저장 전" in dialog.section.currentText()
    field.clear()
    assert not dialog.pending and "저장 전" not in dialog.section.currentText()
    field.setText("1")
    QTest.keyClick(field, Qt.Key_Return)
    field.setText("2")
    dialog.note.setText("직후 조정")
    dialog.save()
    folder, result = design_road.run(dialog.saved, tmp_path)
    v = MassReview(None, folder, result, result["sections"][dialog.saved_index], query="40직전")
    assert v.find.text() == "40직전" and "별도 표시" in v.count.text()
    assert v.index == 5 and v.editor().section.currentIndex() == 5
    v.find.setText("STA40m직후")
    assert v.table.isRowHidden(4) and not v.table.isRowHidden(5)
    v.close()


def test_direct_edit_keeps_current_row(view, monkeypatch):
    home = RoadDialog()
    home.project.setText(str(view.source_file))
    home.output.setText(str(view.saved_folder.parent))
    home.record = dict(view.record, project_sha256=view.saved_digest)
    home.selected = view.model.rows[5]
    home.edition = view.edition
    home.query = "40 직후"
    start = []
    def edit(self):
        assert self.section.currentIndex() == 5
        self.manual["subgrade"][2].setText("0")
        self.note.setText("선택 단면 확인")
        self.save()
        return self.result()
    monkeypatch.setattr(MassDialog, "exec", edit)
    monkeypatch.setattr(home, "start", lambda **kwargs: start.append(kwargs))
    home.edit_mass()
    assert start[0]["station"]["face"] == "after" and start[0]["query"] == "40 직후"
    assert start[0]["reopen"] and start[0]["edition"] == view.edition
    home.close()
