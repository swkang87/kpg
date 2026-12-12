"""편집 창의 자동 후보 분석, 원본 미리보기, 영역 검토와 적용·취소를 한 세션에서 시험한다."""
import pytest
pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("scipy")
pytest.importorskip("rasterio")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from kpg.cloud_edit_dialog import AutoSettings, EditDialog
from test_cloud_edit_dialog import app, wait, drag, pos  # noqa: F401 (fixture)
from test_cloud_classify import scene


def test_panel_class_preview_restrict_change_and_undo(app, tmp_path, monkeypatch):
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args[-1]))
    source = scene(tmp_path / "검토 자료.laz")
    dialog = EditDialog(None, source)
    dialog.show()
    wait(dialog)
    options = AutoSettings(dialog, dialog.rules, dialog.green)
    options.controls["vehicle_low"].setValue(3.)
    options.accept()
    assert "차량" in errors.pop()
    options.defaults()
    options.accept()
    assert options.green == .08 and options.rules == dialog.rules
    dialog.auto.click()
    wait(dialog)
    assert dialog.review and dialog.review_panel.isVisible()
    assert not dialog.editor.can_undo and not dialog.classify.isEnabled()
    assert dialog.view.preview is dialog.review
    dialog.preview.click()
    assert dialog.view.preview is None
    dialog.kinds["building"].click()
    wait(dialog)
    assert len(dialog.editor.selected) == 100 and dialog.code.currentData() == 6
    assert not dialog.remove.isEnabled()
    view = dialog.view
    drag(view, pos(view, 200004, 600004), pos(view, 200007.2, 600007.2))
    wait(dialog)
    assert len(dialog.editor.selected) == 25
    dialog.code.setCurrentIndex(dialog.code.findData(11))
    dialog.classify.click()
    assert dialog.editor.can_undo and "75점" in dialog.kinds["building"].text()
    dialog.kinds["vehicle"].click()
    wait(dialog)
    assert len(dialog.editor.selected) == 32 and dialog.code.currentData() == 64
    dialog.classify.click()
    assert not dialog.kinds["vehicle"].isEnabled()
    dialog.undo.click()
    assert dialog.review is None and dialog.editor.can_redo
    dialog.redo.click()
    dialog.auto.click()
    wait(dialog)
    assert dialog.review and dialog.review.counts()["vehicle"] == 0
    dialog.items[2].setCheckState(Qt.CheckState.Unchecked)
    assert not dialog.review_panel.isVisible() and dialog.review is None
    dialog.reject()
    assert not errors


def test_wire_preview_external_conflicts_and_manual_undo(app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from test_cloud_classify21 import line_scene, table

    source, n = line_scene(tmp_path / "모의 전선.laz")
    csv = table(tmp_path / "예측.csv", source, [(61*65+1, 5, .92)])
    dialog = EditDialog(None, source)
    dialog.show()
    wait(dialog)
    options = AutoSettings(dialog, dialog.rules, dialog.green)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(csv), ""))
    options.browse()
    assert options.predictions == csv
    dialog.predictions = options.predictions
    options.defaults()
    assert options.predictions is None
    dialog.auto.click()
    wait(dialog)
    assert "불일치 보류 1점" in dialog.remaining.text()
    dialog.kinds["wire"].click()
    wait(dialog)
    assert len(dialog.editor.selected) == n-1 and dialog.code.currentData() == 14
    dialog.classify.click()
    assert dialog.editor.can_undo
    dialog.undo.click()
    assert dialog.review is None and dialog.editor.can_redo
    dialog.reject()
