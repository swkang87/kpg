"""횡단면도 작성과 검산의 파일, 화면 상태 및 작업 스레드를 확인한다."""
from pathlib import Path
from threading import Event, get_ident
from time import monotonic, sleep

import pytest
from PIL import Image

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from PySide6.QtCore import QEvent, QSettings
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication

from kpg import sheet_dialog as ui
from kpg.desktop import Window

pytestmark = pytest.mark.unit


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def wait(view):
    end = monotonic() + 30
    while view.job and monotonic() < end:
        QApplication.processEvents()
        sleep(.005)
    assert view.job is None
    QApplication.processEvents()


@pytest.fixture
def view(app, tmp_path):
    window = ui.SheetDialog()
    window.show()
    window.output.setText(str(tmp_path / "도면 및 검산"))
    app.processEvents()
    yield window
    wait(window)
    window.close()
    window.deleteLater()
    app.sendPostedEvents(window, QEvent.Type.DeferredDelete)


def test_menu_only_when_idle(app, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(ui, "launch", opened.append)
    win = Window(settings=QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))
    try:
        assert win.a_sheets in win.field_menu.actions()
        win.a_sheets.trigger()
        win.job = object()
        win.a_sheets.trigger()
        assert opened == [win]
    finally:
        win.job = None
        win.close()
        win.deleteLater()
        app.sendPostedEvents(win, QEvent.Type.DeferredDelete)


def _publish(output):
    folder = output / "횡단면도"
    folder.mkdir(parents=True)
    for name in ("sheets.json", "sheets.dxf", "sheets.pdf"):
        (folder / name).touch()
    for i in (1, 2):
        Image.new("RGB", (420, 297), "white").save(folder / f"sheet-{i:03d}.png")
    sections = [dict(sheet=1, label="10 m 직전", bbox=[12, 82, 102, 132], cut_m2=3., fill_m2=0., issue=""),
                dict(sheet=2, label="10 m 직후", bbox=[475, 102, 675, 152], cut_m2=None, fill_m2=None, issue="지반 결측")]
    return folder, dict(template=dict(paper="A3", scale_x=100, scale_y=50), pages=2,
                        status="review", issues=["10 m 직후 지반 결측"], sections=sections)


def test_generate_preview_zoom_open_and_clear(view, tmp_path, monkeypatch):
    gate = Event()
    calls, opened = [], []

    def worker(*args):
        calls.append((*args, get_ident()))
        assert gate.wait(5)
        return _publish(args[-1])

    monkeypatch.setattr(ui, "_run", worker)
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())) or True)
    view.site.click()
    assert Path(view.source.text()).name == "trial_site.json"
    view.road.click()
    assert Path(view.source.text()).name == "trial_road.json"
    for name, field in (("history.json", view.source), ("서식.json", view.template)):
        path = tmp_path / name
        path.touch()
        field.setText(str(path))
    try:
        view.generate.click()
        view.close()
        view.start()
        assert view.job and view.isVisible() and view.progress.isVisible()
        assert not view.inputs.isEnabled() and not view.generate.isEnabled()
    finally:
        gate.set()
    wait(view)
    mode, source, template, output, thread = calls[0]
    assert not mode and source.name == "history.json" and template.name == "서식.json"
    assert output == tmp_path / "도면 및 검산" and thread != get_ident() and len(calls) == 1
    assert "세로 1:50" in view.status.text() and len(view.model.rows) == 2
    assert view.preview.image.width() == 420
    view.zoom.click()
    assert view.preview.image.width() == 90
    view.table.selectRow(1)
    assert view.page.currentIndex() == 1 and view.reason.toPlainText() == "지반 결측"
    assert view.preview.image.width() == 200 and view.preview.image.height() == 50
    assert view.model.rows[1]["cut_m2"] == "미산정"
    view.page.setCurrentIndex(0)
    assert view.table.currentIndex().row() == 0 and view.preview.image.width() == 90
    view.filter.setCurrentIndex(1)
    assert len(view.model.rows) == 1 and view.page.currentIndex() == 1
    view.filter.setCurrentIndex(2)
    assert view.reason.toPlainText() == "10 m 직후 지반 결측" and not view.zoom.isEnabled()
    for name in ("sheets.pdf", "sheets.dxf", ""):
        view.files[name].click()
        assert opened[-1] == view.folder / name
    (view.folder / "sheets.pdf").unlink()
    view.files["sheets.pdf"].click()
    assert len(opened) == 3 and "파일" in view.status.text()
    view.template.clear()
    assert not view.folder and view.model.rowCount() == 0 and view.preview.image.isNull()
    assert not any(action.isEnabled() for action in view.files.values())


def test_check_copy_issues_and_hold_leave_original_results(view, tmp_path, monkeypatch):
    checks = []

    def worker(mode, source, other, output):
        if not mode:
            return _publish(output)
        checks.append((source, other))
        folder = output / "검산"
        folder.mkdir()
        (folder / "comparison.csv").touch()
        rows = [dict(sheet=1, label="시점", cut_m2=1., fill_m2=0., delta_cut_m2=0., delta_fill_m2=0.,
                     length_m=None, delta_cut_m3=None, delta_fill_m3=None, status="same", issue=""),
                dict(sheet=1, label="10 전", cut_m2=1.75, fill_m2=0., delta_cut_m2=.75, delta_fill_m2=0.,
                     length_m=10., delta_cut_m3=3.75, delta_fill_m3=0., status="changed", issue="토공선 변경"),
                dict(sheet=1, label="20", cut_m2=1., fill_m2=0., delta_cut_m2=0., delta_fill_m2=0.,
                     length_m=10., delta_cut_m3=3.75, delta_fill_m3=0., status="same", issue=""),
                dict(sheet=1, label="30", cut_m2=1., fill_m2=0., delta_cut_m2=0., delta_fill_m2=0.,
                     length_m=10., delta_cut_m3=-1e-6, delta_fill_m3=0., status="same", issue=""),
                dict(sheet=2, label="40 후", cut_m2=None, fill_m2=None, delta_cut_m2=None, delta_fill_m2=None,
                     length_m=0., delta_cut_m3=None, delta_fill_m3=None, status="hold", issue="토공선 누락")]
        return folder, dict(rows=rows, status="review", issues=["토공선 변경", "토공선 누락", "추가 객체"])

    monkeypatch.setattr(ui, "_run", worker)
    view.road.click()
    view.generate.click()
    wait(view)
    first = view.folder
    view.compare.click()
    assert view.tabs.currentIndex() == 1 and view.preview.isHidden()
    assert Path(view.drawing.text()) == first / "sheets.dxf"
    drawing = tmp_path / "편집한 사본.DXF"
    drawing.touch()
    view.drawing.setText(str(drawing))
    view.generate.click()
    wait(view)
    assert checks == [(first / "sheets.json", drawing)]
    assert "변경 1" in view.status.text() and "보류 1" in view.status.text()
    assert view.files["comparison.csv"].isVisible() and not view.files["sheets.pdf"].isVisible()
    assert view.model.rows[0]["delta_cut_m3"] == "시점"
    view.filter.setCurrentIndex(1)
    changed, affected, held = view.model.rows
    assert "구간량 변동 2곳" in view.status.text()
    assert affected["state"] == "일치" and "이전 단면" in affected["issue"]
    assert changed["state"] == "변경" and changed["delta_cut_m2"] == .75
    assert changed["delta_cut_m3"] == 3.75
    assert held["state"] == "보류" and held["delta_cut_m2"] == held["delta_cut_m3"] == "미산정"
    view.filter.setCurrentIndex(2)
    assert view.model.rows[2]["issue"] == "추가 객체"
    view.drawing.clear()
    assert not view.folder and not view.model.rowCount()
    view.tabs.setCurrentIndex(0)
    assert view.folder == first and not view.preview.image.isNull()
    view.output.clear()
    assert not any(view.results)


def test_validation_and_worker_error(view, tmp_path, monkeypatch):
    def broken(*args):
        raise ValueError("도면 번호를 확인하세요")

    monkeypatch.setattr(ui, "_run", broken)
    view.generate.click()
    assert not view.job and "설계 입력" in view.status.text()
    view.road.click()
    view.template.setText(str(tmp_path / "없음.json"))
    view.generate.click()
    assert not view.job and "도면 서식" in view.status.text()
    view.template.clear()
    view.generate.click()
    wait(view)
    assert "도면 번호" in view.status.text() and not view.folder and view.inputs.isEnabled()
    view.tabs.setCurrentIndex(1)
    view.manifest.setText(view.source.text())
    view.generate.click()
    assert not view.job and "DXF" in view.status.text()
