"""실제 Qt 창과 합성 사진·점군을 사용한다. 외부 엔진 호출만 대체한다."""
import json
import time

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
rasterio = pytest.importorskip("rasterio")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog

from kpg import engine
from kpg.__main__ import main
from kpg.config import InputError
from kpg.desktop import Window, apply_style, current_stage
from kpg.imagery import load_ortho
from kpg.report import sha256
from kpg.workspace import Workspace, export_file
from test_engine import products
from test_verify_ab import build


@pytest.fixture
def window(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    apply_style(app)
    win = Window()
    win.errors = []
    monkeypatch.setattr(win, "_error", win.errors.append)
    win.show()
    app.processEvents()
    yield win
    if win.job:
        win.stop_job()
        idle(win)
    win.close()
    win.deleteLater()
    app.sendPostedEvents(win, QEvent.Type.DeferredDelete)


def idle(win):
    # Windows에서 작업 스레드가 파일 입출력 사이에 Python 실행권을 얻도록 양보한다.
    limit = time.monotonic() + 60
    while win.job is not None and time.monotonic() < limit:
        QApplication.processEvents()
        time.sleep(0.01)
    QApplication.processEvents()
    assert win.job is None, win.status.text()


def fake_engine(project, quality, mode, emit, cancel):
    emit("[INFO] Running opensfm stage")
    products(project)


def test_desktop_process_preview_reopen_export(site, window, monkeypatch):
    root = site.base / "처리 결과"
    monkeypatch.setattr(engine, "_docker", fake_engine)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(root))
    window.open_path(site.photos)
    idle(window)
    assert window.start.isEnabled() and window.quality.isEnabled()
    assert window.view.currentWidget() is window.photo
    assert window.count.text() == "3장"
    assert not window.tabs[1].isEnabled()
    window.start.click()
    assert window.stop.isEnabled() and not window.import_button.isEnabled()
    idle(window)
    assert not window.errors
    project = window.data.path
    assert project.parent == root and window.data.info["mode"] == "raw"
    assert "opensfm" in window.console.toPlainText()
    window.log_button.click()
    assert window.console.isVisible()
    window.log_button.click()
    assert not window.console.isVisible()
    assert window.view.currentWidget() is window.cloud
    assert not window.start.isVisible()
    window.tabs[2].click()
    assert window.view.currentWidget() is window.ortho
    assert window.data.ortho.crs == window.data.cloud.crs == "EPSG:32652"
    for button, source in ((window.export_cloud, project / engine.CLOUD),
                           (window.export_ortho, project / engine.ORTHO)):
        saved = site.base / source.name
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(saved), ""))
        button.click()
        idle(window)
        assert sha256(saved) == sha256(source)
        assert not window.errors
    window.photos.setCurrentIndex(window.model.index(1))
    assert window.view.currentWidget() is window.photo
    assert window.data.photos[1].path.name in window.caption.text()
    window.open_path(project / engine.CLOUD)
    idle(window)
    assert not window.tabs[0].isEnabled() and not window.export_ortho.isVisible()
    window.open_path(project / "process.json")
    idle(window)
    assert not window.errors and window.view.currentWidget() is window.cloud
    assert window.tabs[0].isEnabled() and window.export_ortho.isVisible()


def test_open_verified_input_and_process_b(site, window, monkeypatch):
    site.cfg["rtk"]["non_fixed_policy"] = "downweight"
    selection = site.run("make-geo")
    a, gcp = build(site, selection, "A")
    b, _ = build(site, selection, "B")
    record = site.run("verify-ab", "--a", a, "--b", b, "--selection", selection, "--gcp-run", gcp)
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (args[3][1], True))
    monkeypatch.setattr(engine, "_docker", fake_engine)
    window.open_path(record / "ab_manifest.json")
    idle(window)
    assert window.data.mode == "B" and not window.quality.isEnabled()
    assert window.data.path == b / "images"
    assert len(window.photo.marks) == 2
    window.marks.click()
    assert not any(mark.isVisible() for mark in window.photo.marks)
    window.marks.click()
    assert all(mark.isVisible() for mark in window.photo.marks)
    window.process_into(site.base / "출력")
    idle(window)
    assert not window.errors
    assert window.data.info["mode"] == "B"
    assert (window.data.path / "gcp_list.txt").read_bytes() == (b / "gcp_list.txt").read_bytes()


def test_prepare_site_in_window(site, window, monkeypatch):
    config = site.save()
    output = site.base / "시험 사본"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(config), ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(output))
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (args[3][0], True))
    window.home_ab.click()
    idle(window)
    assert not window.errors
    assert window.data.mode == "A" and window.data.path.is_relative_to(output)
    assert "경고 [few_gcps]" in window.console.toPlainText()
    assert (window.data.verified / "ab_manifest.json").is_file()
    assert not window.start.isEnabled()  # exclude 정책으로 사진 두 장만 남았다.
    assert len(window.photo.marks) == 2 and window.marks.isVisible()


def test_cancel_and_retry(site, window, monkeypatch):
    def waiting(project, quality, mode, emit, cancel):
        assert cancel.wait(5)
        raise engine.Cancelled("중단")

    monkeypatch.setattr(engine, "_docker", waiting)
    window.open_path(site.photos)
    idle(window)
    window.process_into(site.base / "중단")
    window.stop.click()
    idle(window)
    assert window.start.isEnabled() and not window.errors
    assert not window.export_cloud.isVisible()
    monkeypatch.setattr(engine, "_docker", fake_engine)
    window.process_into(site.base / "재시도")
    idle(window)
    assert not window.errors and window.export_cloud.isVisible()


def test_failed_load_preserves_existing_project(site, window):
    window.open_path(site.photos)
    idle(window)
    original = window.data
    bad = site.base / "미완료"
    bad.mkdir()
    (bad / "process.json").write_text('{"status":"failed"}')
    window.open_path(bad)
    idle(window)
    assert window.errors and window.data is original
    assert window.start.isEnabled()


def test_no_overwrite_or_partial_export(tmp_path, monkeypatch):
    source = tmp_path / "source.tif"
    target = tmp_path / "copy.tif"
    source.write_bytes(b"original")
    with pytest.raises(InputError):
        export_file(source, source)
    with pytest.raises(InputError):
        export_file(source, target.with_suffix(".jpg"))

    def broken(src, dst, length):
        dst.write(b"start")
        raise OSError("disk full")

    monkeypatch.setattr("shutil.copyfileobj", broken)
    with pytest.raises(OSError):
        export_file(source, target)
    assert not target.exists() and source.read_bytes() == b"original"


def test_scaled_rgb_geotiff_and_transparency(tmp_path):
    path = tmp_path / "축소.tif"
    with rasterio.open(path, "w", driver="GTiff", width=100, height=50, count=4, dtype="uint8",
                       crs="EPSG:5187", transform=rasterio.transform.from_origin(100, 200, .02, .02)) as ds:
        pixels = np.zeros((4, 50, 100), dtype=np.uint8)
        pixels[0, :, :50] = 219
        pixels[3, :, :50] = 255
        ds.write(pixels)
    preview = load_ortho(path, limit=20)
    assert (preview.width, preview.height) == (100, 50)
    assert (preview.image.width(), preview.image.height()) == (20, 10)
    assert preview.image.pixelColor(1, 1).red() == 219
    assert preview.image.pixelColor(18, 1).alpha() == 0
    assert Workspace.open(path).ortho.crs == "EPSG:5187"


def test_cli_output_record(site, monkeypatch):
    monkeypatch.setattr(engine, "_docker", fake_engine)
    dest = site.base / "점군 생성"
    assert main(["process", "--photos", str(site.photos), "--output", str(dest)]) == 0
    folder = next(dest.iterdir())
    record = folder / "process.json"
    entry = json.loads(record.read_text(encoding="utf-8"))
    assert entry["status"] == "success"
    record.write_text(json.dumps({**entry, "points": 12345}), encoding="utf-8")
    with pytest.raises(InputError, match="점 수"):
        Workspace.open(folder)
    record.write_text(json.dumps(entry), encoding="utf-8")
    with rasterio.open(folder / engine.ORTHO, "r+") as ds:
        ds.crs = "EPSG:5187"
    with pytest.raises(InputError, match="좌표계"):
        Workspace.open(folder)


def test_stage_names():
    assert current_stage("[INFO] Running opensfm stage") == 1
    assert current_stage("[INFO] Running openmvs stage") == 2
    assert current_stage("[INFO] Running odm_orthophoto stage") == 3
    assert current_stage("[INFO] Finished odm_orthophoto stage") is None
    assert current_stage("점군 및 정사사진 확인") == 4
