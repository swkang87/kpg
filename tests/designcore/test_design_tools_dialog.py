"""도로 기준 검토 기록과 지형·원표 검증 도구를 편집기에서 직접 실행한다."""
import json
import time

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
from kpg.design_editor import DesignEditor
from kpg.design_review_dialog import ReviewDialog
from kpg.design_tools_dialog import DesignTools
from kpg.design_road_dialog import _example
from kpg.desktop import apply_style


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr("kpg.design_backup.location", lambda: tmp_path / "임시 상태")
    qapp = QApplication.instance() or QApplication([])
    apply_style(qapp)
    yield qapp
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    for dialog in qapp.topLevelWidgets():
        if isinstance(dialog, (DesignEditor, DesignTools)):
            wait(dialog)
            dialog.close()
            dialog.deleteLater()
    qapp.processEvents()


def wait(widget):
    timeout = time.monotonic() + 45
    while widget.job or (isinstance(widget, DesignEditor) and (widget.pending or widget.timer.isActive())):
        assert time.monotonic() < timeout
        QApplication.processEvents()
        time.sleep(.005)
    QApplication.processEvents()


def test_audit_existing_and_generated_then_ground(app, tmp_path):
    dialog = DesignTools()
    dialog.show()
    dialog.output.setText(str(tmp_path / "성과 검증"))
    dialog.execute.click()
    assert not dialog.job and not dialog.folder
    dialog.mode.setCurrentIndex(2)
    dialog.execute.click()
    assert dialog.job and not dialog.inputs.isEnabled()
    dialog.close()
    assert dialog.isVisible()
    wait(dialog)
    assert dialog.open_report.isEnabled(), dialog.status.text()
    assert dialog.model.rowCount() == 2 and (dialog.folder / "audit.xlsx").exists()
    for index, n in ((1, 20), (2, 18), (3, 0)):
        dialog.detail.setCurrentIndex(index)
        assert dialog.model.rowCount() == n
    source, = (tmp_path / "성과 검증").glob("design-road-*/road.json")
    dialog.mode.setCurrentIndex(0)
    assert dialog.folder is None and not dialog.open_report.isEnabled()
    dialog.source.setText(str(source))
    dialog.reference.setText(str(_example().with_name("audit_road.csv")))
    dialog.execute.click()
    wait(dialog)
    assert json.loads((dialog.folder / "audit.json").read_bytes())["quantity_complete"]
    dialog.mode.setCurrentIndex(1)
    dialog.example.click()
    dialog.execute.click()
    wait(dialog)
    assert dialog.folder, dialog.status.text()
    report = json.loads((dialog.folder / "ground.json").read_bytes())
    assert report["transfer_ready"] and (dialog.folder / report["design"]).is_file()
    assert dialog.model.rowCount() == len(report["surfaces"])
    dialog.source.setText(str(_example()))
    assert not dialog.folder and dialog.model.rowCount() == 0
    dialog.execute.click()
    wait(dialog)
    assert dialog.folder is None and dialog.status.text() and dialog.execute.isEnabled()


def test_confirm_then_edit_reopen_and_undo(app, tmp_path):
    view = DesignEditor()
    view.show()
    view.demo.click()
    wait(view)
    assert view.review_button.isEnabled() and len(view.record["reviews"]) == 2
    seen = []

    def confirm():
        dialog = view.findChild(ReviewDialog)
        try:
            dialog.apply.click()
            seen.append(dialog.updated)
            for key, value in dict(reviewer="검토자", scope="합성 예제", road_type="도로",
                                   design_speed_kmh="60", max_superelevation_pct="6",
                                   review_note="개별 확인", exception_reason="예외 사유 보존").items():
                dialog.fields[key].setText(value)
            dialog.confirmed.click()
            dialog.apply.click()
            seen.append(dialog.notice.text())
        finally:
            if dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(10, confirm)
    view.review_button.click()
    wait(view)
    assert seen[0] is None and view.record["reviews"][0]["status"] == "예외 검토", seen
    view.form.ips.table.item(1, 2).setText("180")
    wait(view)
    assert "재검토 필요" in view.review_button.text()
    assert view.record["reviews"][0]["stale"]
    detail = ReviewDialog(view)
    assert "예외 사유 보존" in detail.history.toPlainText()
    assert detail.fields["review_note"].text() == "개별 확인" and not detail.confirmed.isChecked()
    detail.deleteLater()
    view.undo()
    wait(view)
    assert view.record["reviews"][0]["status"] == "예외 검토"
    view.redo()
    wait(view)
    view.save_to(tmp_path)
    wait(view)
    assert view.saved_folder, view.notice.text()
    view.load(view.saved_folder / "input" / "road.json")
    wait(view)
    assert view.record["reviews"][0]["stale"]
    assert view.record["reviews"][0]["exception_reason"] == "예외 사유 보존"
    view.site_demo.click()
    wait(view)
    assert not view.review_button.isVisible()
