"""납품 창의 비동기 미리보기, ZIP 생성 및 검증을 합성 자료로 확인한다."""
from concurrent.futures import CancelledError
from pathlib import Path
from threading import Event
from time import monotonic
from zipfile import ZipFile

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
rasterio = pytest.importorskip("rasterio")
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from kpg import delivery
from kpg.delivery_dialog import DeliveryDialog
from kpg.ortho_model import Source, State, export


def wait(dialog):
    end = monotonic() + 10
    while dialog.job is not None and monotonic() < end:
        QTest.qWait(10)
    assert dialog.job is None
    QApplication.processEvents()


@pytest.fixture
def dialog(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    windows = []

    def show(initial=None):
        w = DeliveryDialog(initial=initial)
        windows.append(w)
        w.show()
        wait(w)
        return w

    yield show
    for w in windows:
        w.interrupt()
        wait(w)
        w.close()
        w.deleteLater()
    app.processEvents()


def test_multiple_sources_preview_scope_and_removal(dialog, tmp_path, monkeypatch):
    def plan(sources, *, include_data):
        names = ["보고서.csv", "도면.dxf"]
        if include_data:
            names.append("표고.tif")
        return [f"{p.name}/{name}" for p in sources for name in names]

    monkeypatch.setattr(delivery, "plan", plan)
    a, b = tmp_path / "결과 A", tmp_path / "한글 결과 B"
    w = dialog(a)
    assert w.files.count() == 2 and w.sources == [a]
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(b))
    w.add_button.click()
    wait(w)
    assert w.sources == [a, b] and w.files.count() == 4
    w.add_button.click()
    assert len(w.sources) == 2 and "이미" in w.status.text()
    w.mode.setCurrentIndex(1)
    wait(w)
    assert w.files.count() == 6 and "6개" in w.file_count.text()
    assert w.files.item(5).text() == "한글 결과 B/표고.tif"
    assert not w.create_button.isEnabled()
    w.output.setText(str(tmp_path / "출력"))
    assert w.create_button.isEnabled()
    w.folders.setCurrentRow(0)
    w.remove_button.click()
    wait(w)
    assert w.sources == [b] and w.files.count() == 3
    w.folders.selectAll()
    w.remove_button.click()
    assert not w.sources and not w.files.count() and not w.create_button.isEnabled()
    assert w.verify_button.isEnabled()


def test_create_and_verify_real_ortho_then_reject_damaged_archive(dialog, tmp_path, monkeypatch):
    raw = tmp_path / "정사사진 원본.tif"
    with rasterio.open(raw, "w", driver="GTiff", width=20, height=20, crs="EPSG:5187",
                       count=3, dtype="uint8", photometric="RGB",
                       transform=rasterio.Affine(.1, 0, 200000, 0, -.1, 600000)) as f:
        f.write(np.full((3, 20, 20), 120, np.uint8))
    folder = export(Source.open(raw), State(), tmp_path / "원본 편집")
    before = {f.name: f.read_bytes() for f in folder.iterdir()}
    w = dialog(folder)
    assert w.names and all(not p.endswith(".tif") for p in w.names)
    w.mode.setCurrentIndex(1)
    wait(w)
    assert any(name.endswith("edited.tif") for name in w.names)
    out = tmp_path / "내보내기 폴더"
    out.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(out))
    w.browse.click()
    w.create_button.click()
    wait(w)
    assert w.created and w.created.is_file(), w.status.text()
    assert w.result.isVisible() and "생성 및 검증 완료" in w.summary.text()
    assert Path(w.location.text()) == w.created
    assert {f.name: f.read_bytes() for f in folder.iterdir()} == before
    with ZipFile(w.created) as z:
        assert set(w.names) <= set(z.namelist())
        size = sum(z.getinfo(name).file_size for name in w.names)
    verify = dialog()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(w.created), ""))
    verify.verify_button.click()
    wait(verify)
    assert "검증 통과" in verify.summary.text()
    assert f"{size:,}바이트" in verify.summary.text()
    assert not verify.created and verify.location.text() == str(w.created)
    damaged = tmp_path / "불완전.zip"
    damaged.write_bytes(b"incomplete")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(damaged), ""))
    verify.verify_button.click()
    wait(verify)
    assert not verify.result.isVisible() and "실패" in verify.status.text()


def test_stale_list_and_worker_errors_are_not_success(dialog, monkeypatch, tmp_path):
    names = ["a.csv"]
    monkeypatch.setattr(delivery, "plan", lambda *args, **kw: names.copy())
    w = dialog(tmp_path)
    w.output.setText(str(tmp_path.parent))
    names.append("추가.csv")
    called = []
    monkeypatch.setattr(delivery, "create", lambda *args, **kw: called.append(True))
    w.create_button.click()
    wait(w)
    assert not called and "새로고침" in w.status.text()
    w.refresh_button.click()
    wait(w)
    assert w.files.count() == 2
    w.create_button.click()
    wait(w)
    assert called and not w.result.isVisible() and "결과 없이" in w.status.text()

    def fail(*args, **kw):
        raise OSError("원본 폴더 누락")

    monkeypatch.setattr(delivery, "plan", fail)
    w.refresh_button.click()
    wait(w)
    assert not w.names and w.files.count() == 0
    assert "원본 폴더 누락" in w.status.text() and not w.create_button.isEnabled()
    assert w.folders.isEnabled() and w.verify_button.isEnabled()


@pytest.mark.parametrize("action", ("create", "verify"))
def test_interrupt_or_close_while_running_keeps_dialog_alive(dialog, tmp_path, monkeypatch, action):
    started = Event()

    def slow(*args, cancel, log, **kw):
        log("파일 처리 중")
        started.set()
        assert cancel.wait(timeout=5)
        raise CancelledError

    monkeypatch.setattr(delivery, "plan", lambda *args, **kw: ["a.csv"])
    monkeypatch.setattr(delivery, action, slow)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(tmp_path / "기존.zip"), ""))
    w = dialog(tmp_path)
    w.output.setText(str(tmp_path.parent))
    (w.create_button if action == "create" else w.verify_button).click()
    assert started.wait(timeout=3)
    assert not w.form.isEnabled() and not w.verify_button.isEnabled()
    if action == "create":
        w.close()
    else:
        w.cancel_button.click()
    wait(w)
    assert w.isVisible() and not w.created and not w.result.isVisible()
    assert w.form.isEnabled() and w.create_button.isEnabled()
    assert "중단" in w.status.text()
