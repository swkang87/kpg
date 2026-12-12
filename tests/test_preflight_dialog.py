"""합성 검수 작업을 별도 창에서 실행하고 결과와 원본을 구분한다."""
from pathlib import Path
from threading import Event, get_ident
from time import monotonic, sleep

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from PySide6.QtCore import QEvent, QSettings
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog

from kpg import preflight_dialog as ui
from kpg.desktop import Window

pytestmark = pytest.mark.unit


def wait(dialog):
    end = monotonic() + 10
    while dialog.job and monotonic() < end:
        QApplication.processEvents()
        sleep(.01)
    assert dialog.job is None


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


@pytest.fixture
def dialog(app, tmp_path, monkeypatch):
    project = tmp_path / "가상 매핑.json"
    project.write_text("{}", encoding="utf-8")
    output = tmp_path / "검토 결과"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(project), ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(output))
    dlg = ui.PreflightDialog()
    dlg.show()
    dlg.pick_project.click()
    dlg.pick_output.click()
    app.processEvents()
    yield dlg
    wait(dlg)
    dlg.close()
    dlg.deleteLater()
    app.sendPostedEvents(dlg, QEvent.Type.DeferredDelete)


def test_menu_separate_from_design_tools(app, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(ui, "launch", opened.append)
    window = Window(settings=QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))
    try:
        assert window.a_preflight in window.field_menu.actions()
        assert "납품 전 토적표·횡단 검수" in window.a_preflight.text()
        window.a_preflight.trigger()
        assert opened == [window]
        window.job = object()
        window.a_preflight.trigger()
        assert opened == [window]
    finally:
        window.job = None
        window.close()
        window.deleteLater()
        app.sendPostedEvents(window, QEvent.Type.DeferredDelete)


def test_review_in_worker_opens_only_generated_results(dialog, monkeypatch, tmp_path):
    release = Event()
    calls, opened = [], []
    summary = "검산 보류\n<합성 단면> 도형을 확인하세요."

    def run(project, output):
        calls.append((project, output, get_ident()))
        assert release.wait(5)
        folder = output / "새 검수"
        folder.mkdir(parents=True)
        for name in ["report.xlsx", "report.json", "overlay.png"]:
            (folder / name).touch()
        return folder, dict(rows=[{}, {}], cad=[{}], issue_count=1, status="review", summary=summary)

    monkeypatch.setattr(ui, "_run", run)
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())) or True)
    try:
        dialog.execute.click()
        assert dialog.job and dialog.progress.isVisible()
        dialog.start()
        dialog.reject()
        dialog.close()
        assert dialog.isVisible() and not dialog.inputs.isEnabled()
        assert not dialog.execute.isEnabled() and not dialog.close_button.isEnabled()
    finally:
        release.set()
    wait(dialog)
    project, output, worker = calls[0]
    assert len(calls) == 1 and worker != get_ident()
    assert project == tmp_path / "가상 매핑.json" and output == tmp_path / "검토 결과"
    assert "보류 1건" in dialog.status.text()
    assert dialog.summary.toPlainText() == summary and dialog.summary.isReadOnly()
    assert dialog.execute.isEnabled() and dialog.close_button.isEnabled()
    assert not opened
    for name, action in dialog.files.items():
        action.click()
        assert opened[-1] == dialog.folder / name
    (dialog.folder / "report.xlsx").unlink()
    dialog.files["report.xlsx"].click()
    assert len(opened) == len(dialog.files)
    assert not dialog.files["report.xlsx"].isEnabled()
    dialog.project.clear()
    assert not dialog.folder and not dialog.summary.toPlainText()
    assert not any(action.isEnabled() for action in dialog.files.values())


def test_no_cad_no_automatic_approval_and_failed_retry(dialog, monkeypatch, tmp_path):
    def run(project, output):
        if output.exists():
            raise ValueError("합성 입력 오류")
        output.mkdir()
        (output / "report.xlsx").touch()
        (output / "report.json").touch()
        return output, dict(rows=[{}], cad=[], issue_count=0, status="ready", summary="검산 완료")

    monkeypatch.setattr(ui, "_run", run)
    dialog.execute.click()
    wait(dialog)
    assert "보류 0건" in dialog.status.text() and "담당자 검토" in dialog.status.text()
    assert not dialog.files["overlay.png"].isEnabled()
    assert dialog.files["report.xlsx"].isEnabled()
    dialog.execute.click()
    wait(dialog)
    assert dialog.summary.toPlainText() == "합성 입력 오류" and dialog.folder is None
    assert not any(action.isEnabled() for action in dialog.files.values())
    assert dialog.inputs.isEnabled() and not dialog.progress.isVisible()


def test_reject_non_json_or_invalid_output(dialog, tmp_path):
    project = dialog.project.text()
    wrong = tmp_path / "잘못된 형식.xlsx"
    wrong.touch()
    dialog.project.setText(str(wrong))
    dialog.execute.click()
    assert dialog.job is None and "JSON" in dialog.status.text()
    dialog.project.setText(project)
    for output in ("", project):
        dialog.output.setText(output)
        dialog.execute.click()
        assert dialog.job is None and "폴더" in dialog.status.text()
