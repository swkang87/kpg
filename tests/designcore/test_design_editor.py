"""도로와 단지의 편집·계산·저장 연결을 실제 Qt 이벤트로 검사한다."""
import json
from threading import Event
import time

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QMessageBox
from kpg.design_editor import DesignEditor
from kpg.desktop import apply_style


def wait(view):
    limit = time.monotonic() + 40
    while view.job or view.timer.isActive() or view.pending:
        assert time.monotonic() < limit
        QApplication.processEvents()
        time.sleep(.005)
    for _ in range(4):
        QApplication.processEvents()


@pytest.fixture
def editor(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr("kpg.design_backup.location", lambda: tmp_path / "자동 사본")
    app = QApplication.instance() or QApplication([])
    apply_style(app)
    view = DesignEditor()
    view.resize(1200, 740)
    view.show()
    yield view
    wait(view)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    view.close()
    view.deleteLater()
    app.sendPostedEvents(view, QEvent.Type.DeferredDelete)


def test_road_selection_width_and_history(editor):
    v = editor
    v.demo.click()
    wait(v)
    assert v.model.rowCount() == 17 and v.save.isEnabled()
    assert v.table.viewport().rect().intersects(v.table.visualRect(v.table.currentIndex()))
    a, b = [i for i, r in enumerate(v.model.rows) if r["station_m"] == 120]
    v.views.stationSelected.emit(a)
    assert v.form.selector.currentText() == "기본"
    assert v.table.currentIndex().row() == a
    v.next.click()
    assert v.form.selector.currentText() == "확폭"
    assert v.index == b
    v.views.widthMoved.emit("right", 4.75)
    assert v.model.rowCount() == 0 and not v.save.isEnabled()
    wait(v)
    assert v.model.rows[a]["right_width_m"] == 3.5
    assert v.index == b and v.model.rows[b]["right_width_m"] == 4.75
    edited = v.record
    v.back.click()
    wait(v)
    assert v.record == v.doc.baseline
    v.forward.click()
    wait(v)
    assert v.record == edited
    v.back.click()
    v.views.ipMoved.emit(1, 90, 27)
    wait(v)
    v.views.profileMoved.emit(1, 53.6)
    wait(v)
    assert v.state.alignment["ips"][1]["n_m"] == 27
    assert v.state.project["profile"][1]["elevation_m"] == 53.6
    assert v.record == v.doc.preview(v.state)
    assert not v.forward.isEnabled()


def test_road_edit_error_undo_then_save(editor, tmp_path):
    v = editor
    v.demo.click()
    wait(v)
    v.form.ips.table.item(1, 2).setText("180")
    wait(v)
    assert "+5.50" in v.delta.text()
    v.form.ips.table.item(1, 2).setText("잘못된 값")
    assert v.record is None and not v.cut.text() and not v.save.isEnabled()
    v.back.click()
    wait(v)
    assert float(v.form.ips.table.item(1, 2).text()) == 180
    v.save_to(tmp_path)
    wait(v)
    assert v.saved_folder and v.saved == v.state
    assert (v.saved_folder/"output"/"road.dxf").exists()
    assert v.explore.isEnabled()
    v.site_demo.click()
    wait(v)
    assert not v.explore.isEnabled()
    v.load(tmp_path/"없는 파일.json")
    wait(v)
    assert v.doc.site and v.save.isEnabled()


def test_site_form_graph_error_then_recovery(editor, tmp_path):
    v = editor
    v.site_demo.click()
    wait(v)
    assert len(v.model.rows) == 16
    v.form.blocks.setCurrentIndex(1)
    assert v.selected_key[0] == "B2"
    v.table.selectRow(3)
    assert v.form.blocks.currentText() == "B1"
    field = v.form.fields["elevation_m"]
    field.setText("49.2")
    field.editingFinished.emit()
    wait(v)
    assert "-150.13" in v.delta.text()
    v.views.vertexMoved.emit("B1", 0, -10, 6)
    wait(v)
    assert v.record is None and not v.save.isEnabled()
    v.undo()
    wait(v)
    v.views.vertexMoved.emit("B1", 0, 10, 7)
    wait(v)
    assert v.model.rows and v.selected_key[0] == "B1"
    v.save_to(tmp_path)
    wait(v)
    path = v.saved_folder / "input" / "site.json"
    assert json.loads(path.read_text(encoding="utf-8"))["blocks"][0]["boundary"][0] == [10, 7]
    v.load(path)
    wait(v)
    assert v.cursor == 0 and v.record == v.doc.baseline


def test_delayed_calculation_does_not_overwrite_newer_edits(editor, monkeypatch):
    v = editor
    v.demo.click()
    wait(v)
    original = v.doc.preview
    release = Event()

    def slow(state):
        assert release.wait(8)
        return original(state)

    monkeypatch.setattr(v.doc, "preview", slow)
    try:
        v.form.ips.table.item(1, 2).setText("170")
        v.timer.stop()
        v._calculate()
        v.form.ips.table.item(1, 2).setText("180")
        v.timer.stop()
        v._calculate()
        assert v.pending and not v.save.isEnabled()
        v.close()
        assert v.isVisible()
    finally:
        release.set()
    wait(v)
    assert v.record == original(v.state)
    assert "+5.50" in v.delta.text()


def test_declining_discard_keeps_road(editor, monkeypatch):
    v = editor
    v.demo.click()
    wait(v)
    v.form.ips.table.item(1, 2).setText("180")
    wait(v)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.No)
    v.site_demo.click()
    v.close()
    assert v.isVisible() and not v.doc.site and v.cursor == 1
