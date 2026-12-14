"""설계 편집에서 표준 토적표, 판 복원, 검토 항목으로의 이동까지 검사한다."""
from copy import deepcopy
import json
from pathlib import Path
import time

import pytest

from kpg.design_document import Document
from kpg.design_section import with_edit

pytestmark = pytest.mark.unit
EXAMPLES = Path(__file__).parents[1] / "examples/design"


def test_face_edit_recalculates_next_interval_only(tmp_path):
    doc = Document(EXAMPLES / "road_edit.json")
    rows = doc.baseline["sections"]
    k = next(i for i, r in enumerate(rows) if r["face"] == "after")
    state = with_edit(doc.initial, rows[k], {"right_width_m": 4.75})
    after = doc.preview(state)["sections"]
    assert after[k]["length_m"] == 0 and after[k]["right_width_m"] == 4.75
    assert after[:k] == rows[:k] and after[k+2:] == rows[k+2:]
    assert after[k+1]["fill_m3"] != rows[k+1]["fill_m3"]
    assert after[k+1]["fill_m2"] == rows[k+1]["fill_m2"]
    assert with_edit(state, after[k], {}) == doc.initial
    assert "section_edits" not in doc.initial.project
    assert state.project["templates"] == doc.initial.project["templates"]
    folder, _ = doc.save(state, tmp_path)
    assert Document(folder / "input" / "road.json").baseline["sections"] == after


@pytest.mark.parametrize("change", ["duplicate", "missing", "template", "invalid", "unknown", "empty"])
def test_stale_or_invalid_edit_does_not_silently_shift(change):
    doc = Document(EXAMPLES / "road_edit.json")
    row = next(r for r in doc.baseline["sections"] if r["face"] == "before")
    state = with_edit(doc.initial, row, {"left_slope_pct": -1.5, "pavement_m": .3})
    edits = state.project["section_edits"]
    if change == "duplicate":
        edits.append(deepcopy(edits[0]))
    elif change == "missing":
        edits[0]["face"] = "single"
    elif change == "template":
        edits[0]["template"] = "다른 횡단"
    elif change == "invalid":
        edits[0]["values"]["right_width_m"] = 0
    elif change == "unknown":
        edits[0]["values"]["cut_m2"] = 1
    else:
        edits[0]["values"].clear()
    with pytest.raises(ValueError):
        doc.preview(state)


def test_local_edits_do_not_override_boundary():
    doc = Document(EXAMPLES / "road_edit.json")
    state = deepcopy(doc.initial)
    state.project["pavement_boundary"] = {}
    row = doc.baseline["sections"][0]
    with pytest.raises(ValueError, match="DXF"):
        with_edit(state, row, {"left_width_m": 4.5})


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    pytest.importorskip("qtawesome")
    pytest.importorskip("rasterio")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from kpg.desktop import apply_style
    from kpg.design_editor import DesignEditor
    from kpg.ledger_dialog import LedgerDialog

    monkeypatch.setattr("kpg.design_backup.location", lambda: tmp_path / "자동 사본")
    application = QApplication.instance() or QApplication([])
    apply_style(application)
    yield application
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    for widget in application.topLevelWidgets():
        if isinstance(widget, (DesignEditor, LedgerDialog)):
            wait(application, widget)
            widget.close()
            widget.deleteLater()
    application.processEvents()


def wait(app, view):
    until = time.monotonic()+45
    while view.job or (hasattr(view, "timer") and (view.timer.isActive() or view.pending)):
        assert time.monotonic() < until
        app.processEvents()
        time.sleep(.005)
    app.processEvents()


def test_site_review_relocate_select_and_print(app, tmp_path):
    from shutil import copytree
    from openpyxl import load_workbook
    from kpg.design_editor import DesignEditor
    from kpg.site_review_dialog import SiteReviewDialog
    from kpg.site_review_page import publish

    view = DesignEditor()
    view.show()
    view.site_demo.click()
    wait(app, view)
    view.select(2)
    assert view.selected_key == ("B1", 20, "single")
    field = view.form.fields["elevation_m"]
    field.setText("49.10")
    field.editingFinished.emit()
    wait(app, view)
    assert view.site_review.isEnabled()
    dlg = SiteReviewDialog(view)
    assert not dlg.output.isEnabled()
    dlg.reject()
    view.save_to(tmp_path/"두 블록")
    wait(app, view)
    dlg = SiteReviewDialog(view)
    dlg.show()
    app.processEvents()
    dlg.tabs.setCurrentIndex(1)
    assert not dlg.locator.grab().isNull() and dlg.hit["cut_height_m"] == pytest.approx(.894)
    dlg.junction.click()
    assert dlg.tabs.currentIndex() == 0
    assert dlg.chart.plot.reading.offset == -12
    assert "+0.100" in dlg.chart.diff.text()
    dlg.chart.role.setCurrentIndex(dlg.chart.role.count()-1)
    dlg.probes[2].click()
    assert "-0.89" in dlg.chart.diff.text()
    dlg.pick("변경분")
    assert dlg.selected() == list(range(8))
    dlg.list.setCurrentItem(dlg.entries[9])
    assert dlg.rows[dlg.index]["row"]["block_id"] == "B2"
    assert dlg.hit["offset_m"] == 11.5 and dlg.hit["cut_height_m"] == pytest.approx(-1.178)
    assert dlg.grid.item(5, 6).text() == "+0.000"
    dlg.accept()
    assert view.selected_key == ("B2", 20, "single")
    moved = copytree(view.saved_folder, tmp_path/"한글 경로"/"이동한 판")
    view.load(moved/"history.json")
    wait(app, view)
    assert view.index == 9
    dlg = SiteReviewDialog(view)
    assert dlg.output.isEnabled()
    with pytest.raises(ValueError, match="바깥"):
        publish(moved, view, dlg.review, [9])
    out = publish(tmp_path, view, dlg.review, [9, 2, 2])
    assert (out/"review.pdf").read_bytes().startswith(b"%PDF")
    assert sorted(p.name for p in out.glob("*.png")) == ["S0003.png", "S0010.png"]
    assert (out/"site.dxf").read_bytes() == (moved/"output/site.dxf").read_bytes()
    book = load_workbook(out/"ledger.xlsx", read_only=True)
    assert book["단면별 본체와 사면"]["A21"].value == "S0010"
    book.close()
    (moved/"output/ledger.xlsx").write_bytes(b"changed")
    with pytest.raises(ValueError):
        publish(tmp_path, view, dlg.review, [2])
    dlg.close()


def test_local_warning_saved_and_reopened(app, tmp_path, monkeypatch):
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QDialog
    from kpg.design_edit_dialogs import HistoryDialog, QuantityDialog, SectionDialog
    from kpg.design_editor import DesignEditor
    from kpg.design_backup import Backups
    view = DesignEditor()
    view.show()
    view.demo.click()
    wait(app, view)
    k = next(i for i, row in enumerate(view.model.rows) if row["face"] == "after")
    view.select(k)

    def section(dlg):
        dlg.fields["left_width_m"].setText("0")
        dlg.apply.click()
        assert dlg.updated is None
        dlg.reset.click()
        dlg.fields["right_width_m"].setText("4.75")
        dlg.apply.click()
        return dlg.result()

    monkeypatch.setattr(SectionDialog, "exec", section)
    view.section_button.click()
    assert not view.save.isEnabled()
    wait(app, view)
    assert view.model.rows[k]["section_edit"] == {"right_width_m": 4.75}
    assert view.index == k and "개별" in view.station.text()
    state = view.state
    backups = Backups(view.doc)
    assert backups.restore(backups.entries()[0])[0] == state
    view.undo()
    wait(app, view)
    assert view.record == view.doc.baseline
    view.redo()
    wait(app, view)
    assert view.state == state

    def thresholds(dlg):
        dlg.fields["fill_m3"].setText("-1")
        dlg.apply.click()
        assert dlg.result() != QDialog.Accepted and not dlg.jump.isEnabled()
        dlg.fields["fill_m3"].setText("10")
        dlg.refresh.click()
        assert dlg.jump.isEnabled() and dlg.model.rowCount()
        dlg.jump.click()
        return dlg.result()

    monkeypatch.setattr(QuantityDialog, "exec", thresholds)
    view.warning_button.click()
    assert view.limits == {"fill_m3": 10}
    assert view.warnings and view.index == view.warnings[0]["index"]
    view.note.setText("직후 우측 폭 조정")
    view.save_to(tmp_path / "새 판")
    wait(app, view)
    assert view.saved_folder and view.ledger_button.isEnabled(), view.notice.text()
    folder = view.saved_folder
    output = folder / "output"
    audit = json.loads((output / "quantity_warnings.json").read_bytes())
    assert audit == {"warnings": view.warnings, "limits": view.limits}
    ledger = json.loads((output / "ledger.json").read_bytes())
    assert ledger["project"]["change_note"] == "직후 우측 폭 조정"
    assert any("fill_m3" in issue for issue in ledger["issues"])
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())) or True)
    view.ledger_button.click()
    assert opened == [output / "ledger.xlsx"]
    view.note.setText("다음 판")
    assert not view.ledger_button.isEnabled()
    view.note.clear()
    moved = folder.rename(tmp_path / "이동 설계")
    view.site_demo.click()
    wait(app, view)
    view.load(moved / "history.json")
    wait(app, view)
    assert not view.doc.site and view.saved_folder == moved and view.ledger_button.isEnabled()
    assert view.record["sections"][k]["right_width_m"] == 4.75
    assert view.warnings == audit["warnings"] and view.limits == audit["limits"]
    history = HistoryDialog(view)
    assert history.table.model().rows[0]["note"] == "직후 우측 폭 조정"
    history.deleteLater()
    (moved / "output" / "ledger.xlsx").write_bytes(b"changed")
    view.ledger_button.click()
    assert len(opened) == 1 and "변경" in view.notice.text()
    view.undo()
    wait(app, view)
    assert not view.ledger_button.isEnabled()


def test_site_gui_restore_with_overlay(app, tmp_path):
    from kpg.design_editor import DesignEditor
    view = DesignEditor()
    view.show()
    view.load(EXAMPLES / "trial_site.json")
    wait(app, view)
    field = view.form.fields["elevation_m"]
    field.setText("29.5")
    field.editingFinished.emit()
    wait(app, view)
    assert view.record["cut_m3"] == pytest.approx(422.5)
    assert view.views.overlay_mode.currentIndex() == 1
    assert view.section_button.isHidden()
    view.save_to(tmp_path)
    wait(app, view)
    assert view.saved_folder, view.notice.text()
    view.load(view.saved_folder / "history.json")
    wait(app, view)
    assert view.doc.site and view.ledger_button.isEnabled()
    assert view.doc.baseline["cut_m3"] == pytest.approx(870)
    assert view.record["cut_m3"] == pytest.approx(422.5)
    assert len(view.doc.history_entries) == 1


def test_ledger_window_first_then_alternative_and_hold(app, tmp_path):
    from kpg.ledger_dialog import LedgerDialog
    view = LedgerDialog()
    view.show()
    view.demo.click()
    view.generate.click()
    assert not view.job and not view.excel.isEnabled()
    view.output.setText(str(tmp_path / "공종별 수량"))
    view.generate.click()
    wait(app, view)
    assert view.folder and view.excel.isEnabled() and view.model.rows[0]["raw"] == 248.5
    initial = view.folder
    view.alternative.click()
    assert Path(view.previous.text()) == initial / "ledger.json"
    assert not view.excel.isEnabled() and not view.model.rowCount()
    view.generate.click()
    wait(app, view)
    assert view.folder != initial and view.model.rows[0]["delta"] == -4
    view.previous.clear()
    view.generate.click()
    wait(app, view)
    assert view.detail.isEnabled() and view.excel.isEnabled()
    view.detail.setCurrentIndex(1)
    assert "이전 결과" in view.model.rows[0]["issue"]
    view.previous.setText(str(EXAMPLES / "ledger.json"))
    view.generate.click()
    wait(app, view)
    assert not view.folder and not view.excel.isEnabled()


def test_ledger_demo_does_not_select_unrelated_first_revision(app, tmp_path):
    from kpg.ledger_dialog import LedgerDialog
    project = json.loads((EXAMPLES / "ledger.json").read_bytes())
    project["project_id"] = "OTHER"
    source = tmp_path / "다른 설계.json"
    source.write_text(json.dumps(project), encoding="utf-8")
    view = LedgerDialog()
    view.source.setText(str(source))
    view.output.setText(str(tmp_path / "출력"))
    view.generate.click()
    wait(app, view)
    assert view.folder and view.report["project"]["revision"] == "R01"
    view.alternative.click()
    assert not view.previous.text()
    view.close()


def test_menu(app, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from kpg.desktop import Window
    from kpg import ledger_dialog
    opened = []
    monkeypatch.setattr(ledger_dialog, "launch", opened.append)
    win = Window(settings=QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))
    try:
        assert win.a_ledger in win.field_menu.actions()
        win.a_ledger.trigger()
        win.job = object()
        win.a_ledger.trigger()
        assert opened == [win]
    finally:
        win.job = None
        win.close()
        win.deleteLater()


def test_editor_preserves_long_coordinate_metadata(tmp_path):
    from pyproj import CRS
    from shutil import copyfile
    from kpg.design_history import restore_history
    for name in ("trial_points.csv", "trial_alignment.json"):
        copyfile(EXAMPLES / name, tmp_path / name)
    project = json.loads((EXAMPLES / "trial_road.json").read_bytes())
    project["horizontal_crs"] = CRS.from_epsg(3857).to_wkt()
    assert 160 < len(project["horizontal_crs"]) <= 2048
    project["name"] = "연습용 긴 과업명 " * 20 + "끝"
    path = tmp_path / "도로.json"
    path.write_text(json.dumps(project), encoding="utf-8")
    doc = Document(path)
    state = deepcopy(doc.initial)
    state.project["profile"][1]["elevation_m"] = 30.75
    folder, _ = doc.save(state, tmp_path)
    result = json.loads((folder / "output" / "ledger.json").read_bytes())
    assert result["project"]["horizontal_crs"] == project["horizontal_crs"]
    assert result["project"]["name"] == project["name"]
    assert restore_history(folder / "history.json")[2]["cut_m3"] == pytest.approx(159.75)


def test_gap_from_missing_previous_is_distinct_from_first_row(app):
    from PySide6.QtCore import Qt
    from kpg.design_editor import Quantities
    doc = Document(EXAMPLES / "road_edit.json")
    index = next(i for i, r in enumerate(doc.baseline["sections"]) if r["face"] == "after")
    state = with_edit(doc.initial, doc.baseline["sections"][index], {"left_width_m": 120})
    record = doc.preview(state)
    rows = record["sections"]
    assert rows[index]["issue"] and not rows[index+1]["issue"]
    table = Quantities(None)
    table.update_rows(rows, doc.warnings(state, record))
    for col in (3, 4):
        assert table.data(table.index(0, col)) == ""
        cell = table.index(index+1, col)
        assert table.data(cell) == "미산정"
        assert "직전 단면" in table.data(cell, Qt.ToolTipRole)
