"""실제 대기열 양식과 백그라운드 작업 및 재개 흐름을 합성 자료로 확인한다."""
from concurrent.futures import CancelledError
from pathlib import Path
from time import monotonic, sleep

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from kpg import batch
from kpg.batch_dialog import BatchDialog, ItemSettings
from kpg.field_dialog import Results
from tools.cloud_benchmark import generate


def wait(dialog):
    end = monotonic() + 40
    while dialog.job and monotonic() < end:
        QApplication.processEvents()
        sleep(.005)
    assert dialog.job is None
    QApplication.processEvents()


@pytest.fixture
def dialog(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("KPG_CLOUD_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Discard)
    app = QApplication.instance() or QApplication([])
    widget = BatchDialog(None)
    widget.show()
    app.processEvents()
    yield widget
    if widget.job:
        widget.interrupt()
        wait(widget)
    widget.dirty = False
    widget.reject()


def job(name, source):
    return dict(name=name, command="terrain", inputs={"source": str(source)}, options={})


def test_add_edit_reorder_delete_and_round_trip(dialog, tmp_path, monkeypatch):
    def fill(form):
        form.name.setText(next(names))
        if not form.paths["source"].text():
            form.paths["source"].setText(str(src))
        form.values["resolution"].setText("0.4")
        form.accept()
        assert form.result(), form.notice.text()
        return form.result()

    src = tmp_path / "시험 자료.las"
    generate(src, 8)
    names = iter(("가", "나", "다"))
    monkeypatch.setattr(ItemSettings, "exec", fill)
    dialog.add.click()
    dialog.add.click()
    dialog.up.click()
    assert [item["name"] for item in dialog.jobs] == ["나", "가"]
    dialog.edit.click()
    dialog.down.click()
    assert dialog.jobs[1]["name"] == "다"
    path = tmp_path / "작업 목록.yaml"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(path), ""))
    dialog.save.click()
    assert path.is_file() and not dialog.dirty
    dialog.remove.click()
    assert dialog.table.rowCount() == 1
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(path), ""))
    dialog.load.click()
    assert len(dialog.jobs) == 2 and dialog.jobs[1]["options"]["resolution"] == .4
    assert Path(dialog.jobs[0]["inputs"]["source"]) == src


def test_earlier_reference_protected_when_removing_or_moving_job(dialog, tmp_path):
    jobs = [job("가", tmp_path / "a.las"), job("나", tmp_path / "b.las")]
    dialog._change(batch.validate(jobs), 0)
    form = ItemSettings(dialog, "field-compare", 2)
    form.name.setText("대조")
    form.paths["source"].setText("@가")
    form.paths["reference"].setText("@나")
    form.accept()
    assert form.result(), form.notice.text()
    dialog._change(form.request, 2)
    dialog.up.click()
    assert dialog.jobs[2]["name"] == "대조"
    dialog.table.selectRow(0)
    dialog.remove.click()
    assert len(dialog.jobs) == 3
    assert dialog.log.toPlainText()


def test_run_actual_terrain_and_resume_previous_success(dialog, tmp_path, monkeypatch):
    pytest.importorskip("contourpy")
    src = tmp_path / "합성 지형.las"
    generate(src, 80)
    dialog._change(batch.validate([job("지형", src)]), 0)
    parent = tmp_path / "결과"
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(parent))
    dialog.browse.click()
    dialog.run.click()
    assert dialog.job and not dialog.edit.isEnabled() and dialog.stop.isVisible()
    wait(dialog)
    assert dialog.table.item(0, 4).text() == "성공", dialog.log.toPlainText()
    assert dialog.progress.value() == 1 and dialog.result_button.isEnabled()
    previous = dialog.folder
    first = dialog.items[0]["result"]
    assert (Path(first) / "dtm.tif").is_file()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(previous))
    dialog.previous.click()
    assert dialog.resume == previous
    dialog.run.click()
    wait(dialog)
    assert dialog.folder != previous
    assert dialog.table.item(0, 4).text() == "재사용", dialog.log.toPlainText()
    dialog.result_button.click()
    wait(dialog)
    result = dialog.findChild(Results)
    assert result and result.folder == Path(first)
    result.accept()
    (Path(first) / "settings.json").write_text("{}", encoding="utf-8")
    dialog.result_button.click()
    wait(dialog)
    assert "결과 확인 실패" in dialog.log.toPlainText()


def test_busy_close_requests_cancellation_and_protects_unsaved_queue(dialog, tmp_path, monkeypatch):
    def blocking(jobs, output, *, cancel, keep_going, progress, **kw):
        assert keep_going
        progress(output, dict(items=[dict(name="테스트", command="terrain", status="running")]))
        assert cancel.wait(timeout=5)
        raise CancelledError

    monkeypatch.setattr(batch, "run_batch", blocking)
    dialog._change(batch.validate([job("테스트", tmp_path / "지형.las")]), 0)
    dialog.output.setText(str(tmp_path))
    dialog.keep.click()
    dialog.run.click()
    dialog.close()
    wait(dialog)
    assert dialog.isVisible() and dialog.run.isEnabled()
    assert "중단" in dialog.log.toPlainText()
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Cancel)
    dialog.close()
    assert dialog.isVisible()


def test_continue_after_error_and_retry_only_failed_job(dialog, tmp_path):
    pytest.importorskip("contourpy")
    missing = tmp_path / "예정.las"
    src = tmp_path / "자료.las"
    generate(src, 80)
    dialog._change(batch.validate([job("예정", missing), job("측량", src)]), 0)
    dialog.keep.click()
    dialog.output.setText(str(tmp_path / "실행"))
    dialog.run.click()
    wait(dialog)
    assert [i["status"] for i in dialog.items] == ["failed", "success"]
    assert dialog.resume == dialog.folder
    generate(missing, 80)
    first = dialog.folder
    dialog.run.click()
    wait(dialog)
    assert dialog.folder != first and dialog.resume is None
    assert [i["status"] for i in dialog.items] == ["success", "reused"]
