"""합성 점으로 검증, 절점 선택·표고 편집, 브레이크라인과 재계산을 확인한다."""
from time import monotonic, sleep

import pytest

pytest.importorskip("scipy")
pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from kpg import evidence, field_tasks, tin_dialog, tin_session
from kpg.config import InputError


@pytest.fixture
def folder(tmp_path):
    source = tmp_path / "합성 절점.csv"
    source.write_text("id,e_m,n_m,z_m\nA,0,0,10\nB,5,0,11\nC,5,5,12\nD,0,4,10\n가,2,2,11\n",
                      encoding="utf-8-sig")
    plan = tmp_path / "기존 제약.json"
    plan.write_text('{"breaklines":[["A","B"]]}', encoding="utf-8")
    return field_tasks.execute("tin", tmp_path / "결과", inputs={"source": source, "plan": plan},
                               options={"datum": "합성 기준"})


def wait(d):
    deadline = monotonic()+60
    while d.job:
        QApplication.processEvents()
        sleep(.01)
        assert monotonic() < deadline
    QApplication.processEvents()


@pytest.fixture
def dialog(folder, monkeypatch):
    app = QApplication.instance() or QApplication([])
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: errors.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    d = tin_dialog.TinDialog(None, folder)
    d.show()
    wait(d)
    try:
        assert not errors
        assert d.view.data.used.sum() == 4
        assert not d.grab().isNull()
        yield d, errors
    finally:
        wait(d)
        d.close()
        d.deleteLater()
        app.processEvents()


def pick(d, name):
    QTest.mouseClick(d.view, Qt.LeftButton, pos=d.view.screen(name).toPoint())
    assert d.view.selected == name


def test_pick_modify_line_undo_redo_new_result(dialog, folder, monkeypatch):
    d, errors = dialog
    original = evidence.verify_result(folder)
    pick(d, "가")
    assert d.height_box.value() == 11
    d.height_box.setValue(10.725)
    d.change.click()
    assert d.view.heights == {"가": 10.725}
    QTest.keyClick(d.view, Qt.Key_Z, Qt.ControlModifier)
    assert not d.save.isEnabled()
    QTest.keyClick(d.view, Qt.Key_Y, Qt.ControlModifier)
    d.line.click()
    pick(d, "가")
    pick(d, "A")
    QTest.keyClick(d.view, Qt.Key_Backspace)
    assert d.view.draft == ["가"]
    pick(d, "D")
    assert not d.save.isEnabled()
    QTest.keyClick(d.view, Qt.Key_Return)
    assert d.view.lines == [["가", "D"]]
    d.undo.click()
    assert not d.view.lines
    d.redo.click()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(folder))
    d.save.click()
    assert d.job is None and "바깥" in d.note.text()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(folder.parent))
    d.save.click()
    wait(d)
    assert not errors
    assert d.output != folder and d.output.parent == folder.parent
    result = tin_dialog.read_drawing(d.output)
    assert result.session.nodes["가"] == (2, 2, 10.725)
    assert result.session.lines == [["A", "B"], ["가", "D"]]
    assert (d.output / "tin_plan.json").is_file()
    assert evidence.verify_result(folder) == original


def test_search_duplicate_cancel_and_changed_source(dialog, folder, monkeypatch):
    d, errors = dialog
    d.line.click()
    for name in ("A", "B"):
        d.search.setText(name)
        QTest.keyClick(d.search, Qt.Key_Return)
    assert d.view.draft == ["A", "B"]
    d.finish.click()
    assert not d.view.lines and "겹치" in d.note.text()
    QTest.keyClick(d.view, Qt.Key_Escape)
    assert not d.line.isChecked() and not d.view.draft
    d.height_box.setValue(15.125)
    d.change.click()
    d.data.session.source.write_text("원본 변경", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(folder.parent))
    d.save.click()
    wait(d)
    assert errors and d.output is None and d.view.heights == {"B": 15.125}
    assert list(folder.parent.iterdir()) == [folder]


@pytest.mark.parametrize("name", ["faces.csv", "nodes.csv", "constraints.csv"])
def test_invalid_file(folder, name):
    (folder / name).write_bytes(b"changed")
    with pytest.raises(InputError):
        tin_dialog.read_drawing(folder)


def test_pressing_return_while_entering_names_does_not_finish_line(dialog):
    d, _ = dialog
    d.line.click()
    for name in ("D", "가", "B"):
        d.search.setText(name)
        QTest.keyClick(d.search, Qt.Key_Return)
        assert not d.view.lines
    QTest.keyClick(d.view, Qt.Key_Return)
    assert d.view.lines == [["D", "가", "B"]]


def test_cancel_rebuild_keeps_changes(dialog, folder, monkeypatch):
    from concurrent.futures import CancelledError

    def until_cancelled(*args, cancel):
        assert cancel.wait(10)
        raise CancelledError()

    d, errors = dialog
    monkeypatch.setattr(tin_session, "rebuild", until_cancelled)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(folder.parent))
    pick(d, "가")
    d.height_box.setValue(11.25)
    d.change.click()
    d.save.click()
    d.stop.click()
    wait(d)
    assert not errors and d.output is None and d.view.heights == {"가": 11.25}
    assert d.save.isEnabled() and d.isVisible()
