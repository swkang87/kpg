"""속성창과 주창 입력의 차이, 저장판·토적표·엑셀의 토사 채택값."""
from copy import deepcopy
import csv
import json

import pytest
from openpyxl import load_workbook

from test_design_132 import app, road
from kpg.design_road import run
from kpg.road_mass import reopen
from kpg.report import sha256

pytestmark = pytest.mark.unit


def open_view(path):
    from kpg.road_mass_review import MassReview
    from PySide6.QtWidgets import QApplication
    folder, _ = run(path, path.parent)
    result = reopen(folder)
    view = MassReview(None, folder, result, result["sections"][1])
    view.show()
    view.activateWindow()
    QApplication.processEvents()
    return view


def type_value(field, value):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    field.setFocus()
    field.selectAll()
    if value:
        QTest.keyClicks(field, value)
    else:
        QTest.keyClick(field, Qt.Key_Delete)


@pytest.mark.parametrize("action,legacy,manual,adopt,total", [
    ("4.25", False, 4.25, 4.3, 103), ("4.25", True, 4.25, 4.25, 102.5),
    ("0", False, 0, 0, 60), ("", False, 0, 0, 60),
    ("restore", False, None, 6, 120), ("", True, None, 6, 120)])
def test_panel_and_saved_quantities(app, tmp_path, action, legacy, manual, adopt, total):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    view = open_view(road(tmp_path, [(10, 4.2)], legacy))
    digest = sha256(view.source_file)
    QTest.keyClick(view.table, Qt.Key_E, Qt.ControlModifier)
    panel = view.panel
    field = panel.fields["soil"]
    assert view.adjusting() and field.hasFocus()
    if action == "restore":
        panel.restore()
    else:
        type_value(field, action)
        QTest.keyClick(field, Qt.Key_Return)
        assert panel.fields["ripping"].hasFocus()
    assert view.index == 1 and view.chart.row["area_m2"]["soil"] == adopt
    assert view.record["sections"][1]["area_m2"]["soil"] == 4.2
    assert not view.ready()
    assert view.chart.pending
    panel.reason.setText("연습")
    panel.save.click()
    assert view.saved and not view.isVisible()
    folder, _ = run(view.saved, tmp_path)
    record = reopen(folder)
    assert sha256(view.source_file) == digest
    assert [s["area_m2"]["soil"] for s in record["sections"]] == [6, adopt, 6]
    assert record["sections"][1]["manual_m2"].get("soil") == manual
    with (folder/"soil.csv").open(encoding="cp949") as f:
        rows = list(csv.DictReader(f))
    assert float(rows[1]["soil_adopted_m2"]) == adopt
    assert sum(float(r["soil_m3"]) for r in rows) == total
    book = load_workbook(folder/"earthwork.xlsx", read_only=True, data_only=True)
    try:
        assert book["단면적"]["E5"].value == manual
        assert book["단면적"]["F5"].value == adopt
        assert book["구간 토량"]["I5"].value == book["구간 토량"]["I6"].value == total/2
        assert book["요약"]["B4"].value == total
    finally:
        book.close()
        view.deleteLater()


def test_series_cancel_and_wrong_input(app, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    view = open_view(road(tmp_path))
    view.execute("sheet")
    p = view.panel
    f = p.fields["soil"]
    QTest.keyClick(f, Qt.Key_F3)
    app.processEvents()
    assert p.series.isChecked()
    type_value(f, "-9")
    QTest.keyClick(f, Qt.Key_Return)
    assert view.index == 1 and f.hasFocus() and not p.changes
    QTest.keyClick(f, Qt.Key_Escape)
    assert view.adjusting() and not p.pending
    type_value(f, "4.25")
    QTest.keyClick(f, Qt.Key_Return)
    assert view.index == 2 and f.hasFocus()
    QTest.keyClick(f, Qt.Key_PageUp)
    assert p.i == view.index == 1 and f.text() == "4.25"
    type_value(f, "9")
    QTest.keyClick(f, Qt.Key_Escape)
    assert f.text() == "4.25" and view.chart.row["area_m2"]["soil"] == 4.3
    QTest.keyClick(f, Qt.Key_F3)
    app.processEvents()
    assert not p.series.isChecked()
    p.restore()
    assert not p.pending
    view.reject()
    assert view.isVisible() and not view.adjusting()
    view.reject()
    view.deleteLater()


def test_ledger_return_and_other_manual(app, tmp_path):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QTableView
    from kpg.mass_adjust import apply_edits
    view = open_view(road(tmp_path, [(0, 3.2), (10, 4.3), (20, 5)]))
    capture = []
    def inspect():
        w = app.activeModalWidget()
        t = w.findChild(QTableView)
        capture.append((t.currentIndex().row(), t.model().rows[-1]["total"]))
        t.selectRow(2)
        w.accept()
    QTimer.singleShot(0, inspect)
    view.open_ledger()
    assert capture == [(1, 84)] and view.index == 2
    data = deepcopy(view.state.project)
    rows = view.record["sections"]
    apply_edits(data, rows, {1: {"ripping": 0}}, "리핑 확인", preserve_reason=True)
    edits = data["edits"]
    assert edits[1]["manual_m2"] == {"soil": 4.3, "ripping": 0}
    assert edits[1]["note"] == "검산 / 리핑 확인"
    assert edits[0] == view.state.project["edits"][0]
    view.close()
    view.deleteLater()


def test_one_time_and_restore_mode(app, tmp_path):
    view = open_view(road(tmp_path, [(0, 3.2), (10, 4.3)]))
    view.execute("edit")
    view.execute("current")
    again = open_view(view.saved)
    assert [r["area_m2"]["soil"] for r in again.record["sections"]] == [3.2, 6, 6]
    assert again.chart.row["hold_soil"]
    again.execute("edit")
    assert "한 번 계산 · 수동 유지" in again.panel.reading.text()
    again.panel.restore()
    assert "입력 자동" in again.panel.reading.text()
    assert not again.chart.row.get("hold_soil") and again.chart.pending
    again.panel.save.click()
    folder, _ = run(again.saved, tmp_path)
    saved = reopen(folder)
    assert not saved["sections"][1].get("hold_soil")
    assert saved["summaries"][0]["cut_m3"] == 106
    view.deleteLater()
    again.deleteLater()


def test_round_and_deduct_once(app, tmp_path):
    path = road(tmp_path, [(0, 6), (10, 4.2)])
    data = json.loads(path.read_bytes())
    for edit in data["edits"]:
        edit["manual_m2"]["embankment"] = 2
    data["stations"][1]["deduction"] = dict(target="embankment", evidence="합성 실연장",
        extras=[dict(id="A", kind="foundation", source="시험 설계", volume_m3=12)])
    path.write_text(json.dumps(data), encoding="utf-8")
    view = open_view(path)
    view.execute("edit")
    p = view.panel
    type_value(p.fields["soil"], "4.25")
    assert p.commit() and p.total["cut_m3"] == 103
    assert p.total["fill_m3"] == 18 and p.total["deduction_m3"] == 12
    type_value(p.fields["embankment"], "0")
    assert not p.commit()
    assert p.changes == {1: {"soil": 4.25}}
    p.escape("embankment")
    p.reason.setText("토사 보정")
    p.save.click()
    folder, _ = run(view.saved, tmp_path)
    record = reopen(folder)
    assert record["sections"][1]["note"] == "검산 / 토사 보정"
    assert [r["fill_m3"] for r in record["sections"]] == [0, 8, 10]
    assert [r["cut_m3"] for r in record["sections"]] == [0, 51.5, 51.5]
    view.deleteLater()
