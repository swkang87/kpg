"""합성 LAS에서 평면 편집, 취소, 사본 내보내기를 실제 Qt 입력으로 확인한다."""
from concurrent.futures import CancelledError
from time import monotonic

import laspy
import numpy as np
from pyproj import CRS
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("scipy")
pytest.importorskip("rasterio")
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from kpg.cloud_edit_dialog import EditDialog


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    return QApplication.instance() or QApplication([])


def wait(dialog):
    end = monotonic() + 10
    while dialog.job is not None and monotonic() < end:
        QTest.qWait(10)
    assert dialog.job is None
    QApplication.processEvents()


@pytest.fixture
def edit(app, tmp_path, monkeypatch):
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args[-1]))
    path = tmp_path / "합성 자료.las"
    las = laspy.create(point_format=7, file_version="1.4")
    las.header.add_crs(CRS.from_epsg(32652))
    las.x = np.array([0., 2., 2.05, 2.1, 2.05, 7., 7., 10.])
    las.y = np.array([0., 2., 2.05, 2., 2.1, 5., 5., 8.])
    las.z = np.array([0., 0., 0., 0., 0., 1., 9., 0.])
    las.classification = np.array([1, 2, 2, 2, 2, 3, 5, 1])
    las.red = np.full(8, 204)
    las.write(path)
    data = path.read_bytes()
    dialog = EditDialog(None, path)
    dialog.show()
    wait(dialog)
    assert dialog.editor and not errors
    yield dialog
    wait(dialog)
    if dialog.isVisible():
        dialog.reject()
    assert path.read_bytes() == data
    assert not errors


def pos(view, x, y):
    a, b, _ = view.camera().project([(x, y, 0)])[0]
    return QPoint(round(a), round(b))


def drag(view, start, end, key=Qt.MouseButton.LeftButton):
    QTest.mousePress(view, key, pos=start)
    QTest.mouseMove(view, end)
    QTest.mouseRelease(view, key, pos=end)


def test_rectangle_all_heights_hide_class_and_undo_redo(edit):
    view, editor = edit.view, edit.editor
    view.zoom(1.4)
    drag(view, QPoint(240, 200), QPoint(210, 180), Qt.MouseButton.RightButton)
    assert view.view_state()["zoom"] == pytest.approx(1.4)
    drag(view, pos(view, 6.5, 4.5), pos(view, 7.5, 5.5))
    wait(edit)
    assert list(editor.selected) == [5, 6]
    edit.items[5].setCheckState(Qt.CheckState.Unchecked)
    assert editor.hidden == {5} and not len(editor.selected) and view.rendered_count == 7
    drag(view, pos(view, 6.5, 4.5), pos(view, 7.5, 5.5))
    wait(edit)
    assert list(editor.selected) == [5]
    QTest.keyClick(view, Qt.Key.Key_Delete)
    assert editor.deleted_count == 1 and view.rendered_count == 6
    QTest.keyClick(view, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert editor.deleted_count == 0
    edit.redo.click()
    assert editor.deleted_count == 1
    edit.deleted.click()
    drag(view, pos(view, 6.5, 4.5), pos(view, 7.5, 5.5))
    wait(edit)
    edit.restore.click()
    assert editor.deleted_count == 0 and view.rendered_count == 7
    edit.show_all(False)
    assert view.rendered_count == 0
    edit.show_all(True)
    assert view.rendered_count == 8


def test_polygon_escape_finish_and_brush(edit):
    view = edit.view
    edit.tools["polygon"].click()
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=pos(view, 1, 1))
    QTest.keyClick(view, Qt.Key.Key_Escape)
    assert edit.isVisible() and not view.vertices
    for point in [(1, 1), (3, 1), (3, 3), (1, 3)]:
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=pos(view, *point))
    QTest.keyClick(view, Qt.Key.Key_Return)
    wait(edit)
    assert list(edit.editor.selected) == [1, 2, 3, 4]
    edit.tools["brush"].click()
    edit.radius.setValue(0.25)
    drag(view, pos(view, 6, 5), pos(view, 8, 5))
    wait(edit)
    assert list(edit.editor.selected) == [5, 6]
    edit.clear.click()
    assert not len(edit.editor.selected)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=pos(view, 2, 2))
    wait(edit)
    assert list(edit.editor.selected) == [1, 2, 3, 4]


def test_candidates_require_confirmation_and_save_separately(edit, tmp_path, monkeypatch):
    editor = edit.editor
    for name in ("ground", "building", "tree", "vehicle"):
        edit.kind.setCurrentIndex(edit.kind.findData(name))
        assert edit.fields["terrain_radius"].isVisible()
    edit.kind.setCurrentIndex(edit.kind.findData("noise"))
    assert edit.fields["min_neighbors"].isVisible() and not edit.fields["cell"].isVisible()
    edit.search.click()
    wait(edit)
    assert list(editor.selected) == [0, 5, 6, 7]
    assert not editor.can_undo and edit.code.currentData() == 7
    edit.classify.click()
    assert editor.can_undo
    edit.items[2].setCheckState(Qt.CheckState.Unchecked)
    edit.color.setCurrentIndex(1)
    assert edit.view.rgb and edit.view.rendered_count == 4
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path))
    edit.export_button.click()
    wait(edit)
    assert edit.output.name == "edited.laz" and edit.output.parent.parent == tmp_path
    assert not edit.isVisible()
    out = laspy.read(edit.output)
    assert list(out.classification) == [7, 2, 2, 2, 2, 7, 7, 7]
    np.testing.assert_array_equal(out.xyz, laspy.read(edit.path).xyz)


def test_keep_changes_when_closing_or_cancelling_export(edit, monkeypatch):
    edit.select("rectangle", [(1, 1), (3, 3)], 0.5)
    wait(edit)
    edit.remove.click()
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No)
    edit.close()
    assert edit.isVisible() and edit.editor.deleted_count == 4
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: "")
    edit.export_button.click()
    assert not edit.output and edit.isVisible()
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    edit.close()
    assert not edit.isVisible()


def test_cancel_running_selection_does_not_close_or_mutate(edit, monkeypatch):
    def slow(*args, cancel, **kwargs):
        assert cancel.wait(timeout=5)
        raise CancelledError()

    monkeypatch.setattr(edit.editor, "select", slow)
    edit.select("rectangle", [(0, 0), (1, 1)], 0.5)
    assert not edit.body.isEnabled() and edit.stop.isEnabled()
    edit.close()
    wait(edit)
    assert edit.isVisible() and edit.body.isEnabled()
    assert not len(edit.editor.selected) and "중단" in edit.info.text()
