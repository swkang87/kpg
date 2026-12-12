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
