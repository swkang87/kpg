"""사용자가 여는 Qt 창에서 .kpg 생성부터 이력 재방문과 장애 복구까지 확인한다."""
import json
import time
import shutil

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from PySide6.QtCore import QEvent, QSettings
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from kpg import engine
from kpg.desktop import Window, apply_style
from kpg.project import Options
from kpg.project_io import ProjectFile
from test_desktop import idle, fake_engine
from test_engine import pair


@pytest.fixture
def gui(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    apply_style(app)
    settings = QSettings(str(tmp_path / "사용자 설정.ini"), QSettings.IniFormat)
    win = Window(settings)
    win.errors = []
    monkeypatch.setattr(win, "_error", win.errors.append)
    monkeypatch.setattr(engine, "_docker", fake_engine)
    win.show()
    app.processEvents()
    yield win
    if win.job:
        win.stop_job()
        idle(win)
    win.session.timer.stop()
    win.session.dirty = False
    win.close()
    win.deleteLater()
    app.sendPostedEvents(win, QEvent.Type.DeferredDelete)


def destination(monkeypatch, path):
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kw: (str(path), ""))


def new_project(win, site, monkeypatch):
    path = site.base / "도로 시험.kpg"
    destination(monkeypatch, path.with_suffix(""))
    win.home_new.click()
    assert path.exists() and win.session.file.path == path
    win.open_path(site.photos)
    idle(win)
    assert win.session.current.path == site.photos
    return path


def test_history_settings_and_recents(gui, site, monkeypatch):
    path = new_project(gui, site, monkeypatch)
    gui.quality.setCurrentIndex(1)
    gui.ground.setCurrentIndex(1)
    gui.resolution.setValue(6.5)
    gui.workers.setValue(2)
    gui.photos.setCurrentIndex(gui.model.index(1))
    gui.photo.zoom(2)
    options = Options("medium", False, 6.5, 2)
    gui.process_into(site.base / "성과")
    assert not gui.save_button.isEnabled() and not gui.history.isEnabled()
    idle(gui)
    assert not gui.errors and gui.history.count() == 2
    assert gui.session.current.role == "result" and gui.session.current.options == options
    assert gui.data.info["resolution"] == 6.5 and not gui.data.info["ground"]
    assert gui.session.file.backup.exists()
    gui.cloud.top_view()
    gui.cloud.zoom(1.5)
    state = gui.cloud.view_state()
    gui.tabs[2].click()
    gui.ortho.zoom(2.5)
    gui.save_button.click()
    assert gui.save_status.text() == "저장됨" and not gui.session.file.backup.exists()
    assert len(json.loads(path.read_text(encoding="utf-8"))["entries"]) == 2
    gui.a_close.trigger()
    assert gui.data is None and gui.recent.count() == 1
    gui.recent.selected.emit(0)
    idle(gui)
    assert gui.view.currentWidget() is gui.ortho and gui.ortho.view_state()["zoom"] == 2.5
    assert gui.cloud.view_state() == state
    gui.history.selected.emit(0)
    idle(gui)
    assert gui.photos.currentIndex().row() == 1 and gui.photo.view_state()["zoom"] == 2
    assert gui.read_options() == options and gui.start.isEnabled()
    gui.workers.setValue(1)
    gui.session.select(1)
    idle(gui)
    assert gui.session.current.options == options  # 과거 결과의 처리 조건은 그대로다.
    gui.a_close.trigger()
    assert gui.session.recents == [path]
    gui.clear_recent.click()
    assert not gui.session.recents and not gui.recent.count() and path.exists()


def test_missing_photos_reconnect_only_after_verification(gui, site, monkeypatch):
    path = new_project(gui, site, monkeypatch)
    gui.workers.setValue(2)
    gui.a_close.trigger()
    moved = site.photos.rename(site.base / "사진 이동")
    wrong = site.base / "다른 현장"
    shutil.copytree(moved, wrong)
    with next(wrong.glob("*.JPG")).open("ab") as stream:
        stream.write(b"altered")
    gui.open_path(path)
    idle(gui)
    assert gui.errors and gui.data is None and gui.home_relink.isVisible()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(wrong))
    gui.home_relink.click()
    idle(gui)
    assert len(gui.errors) == 2 and gui.session.current.path == site.photos
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(moved))
    gui.home_relink.click()
    idle(gui)
    assert gui.data.path == moved and gui.workers.value() == 2
    gui.a_close.trigger()
    gui.open_path(path)
    idle(gui)
    assert gui.data.path == moved and len(gui.errors) == 2


def test_recover_after_unexpected_exit(gui, site, monkeypatch):
    path = new_project(gui, site, monkeypatch)
    gui.a_save.trigger()
    original = path.read_bytes()
    gui.session.timer.setInterval(10)
    gui.quality.setCurrentIndex(1)
    end = time.monotonic() + 5
    while not gui.session.file.backup.exists() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(.01)
    assert path.read_bytes() == original and gui.session.file.backup.exists()
    # 정상 종료 처리를 거치지 않은 상태로 다음 창에서 읽는 상황
    gui.session.dirty = False
    gui.session.close()
    buttons = QMessageBox.StandardButton
    monkeypatch.setattr(QMessageBox, "question", lambda *args: buttons.Cancel)
    gui.open_path(path)
    assert gui.session.file is None and ProjectFile(path).backup.is_file()
    monkeypatch.setattr(QMessageBox, "question", lambda *args: buttons.Yes)
    gui.open_path(path)
    idle(gui)
    assert not gui.errors and gui.session.dirty and gui.read_options().quality == "medium"
    gui.session.close()
    assert not ProjectFile(path).backup.exists()
    assert json.loads(path.read_text(encoding="utf-8"))["entries"][0]["options"]["quality"] == "medium"


def test_conflict_can_save_copy_and_reject_malformed_project(gui, site, monkeypatch):
    path = new_project(gui, site, monkeypatch)
    gui.save_button.click()
    with path.open("ab") as stream:
        stream.write(b" ")
    before = path.read_bytes()
    gui.workers.setValue(2)
    gui.session.autosave()
    assert gui.save_status.text() == "자동저장 실패"
    gui.a_close.trigger()
    assert gui.errors and gui.data.path == site.photos and path.read_bytes() == before
    dest = site.base / "새 폴더" / "복사본.kpg"
    dest.parent.mkdir()
    destination(monkeypatch, dest)
    gui.a_save_as.trigger()
    assert gui.session.file.path == dest and path.read_bytes() == before
    wrong = site.base / "손상.kpg"
    wrong.write_text("[]", encoding="utf-8")
    gui.open_path(wrong)
    assert gui.session.file.path == dest and len(gui.errors) == 2
    gui.session.close()
    gui.open_path(dest)
    idle(gui)
    assert gui.data.path == site.photos and gui.workers.value() == 2


def test_verified_mark_visibility_and_options(gui, site, pair, monkeypatch):
    a, _, verified = pair
    gui.session.add(verified / "ab_manifest.json", "A")
    idle(gui)
    assert not gui.options.isEnabled()
    gui.marks.click()
    destination(monkeypatch, site.base / "기준점.kpg")
    gui.save_button.click()
    gui.session.close()
    gui.recent.selected.emit(0)
    idle(gui)
    assert gui.data.mode == "A" and not gui.marks.isChecked()
    assert gui.photo.marks and not any(mark.isVisible() for mark in gui.photo.marks)
    gui.session.close()
    with (a / "gcp_list.txt").open("ab") as stream:
        stream.write(b" ")
    gui.recent.selected.emit(0)
    idle(gui)
    assert gui.data is None and "gcp_list.txt" in gui.errors[-1]


def test_cloud_color_recovery(gui, tmp_path, monkeypatch):
    import laspy
    from pyproj import CRS
    file = tmp_path / "지면.las"
    cloud = laspy.create(point_format=3, file_version="1.2")
    cloud.header.add_crs(CRS.from_epsg(5187))
    cloud.x, cloud.y, cloud.z = [1, 2, 3], [4, 5, 6], [7, 8, 9]
    cloud.red = [100, 200, 255]
    cloud.write(file)
    gui.open_path(file)
    idle(gui)
    gui.elevation.click()
    expected = gui.cloud._colors.copy()
    dest = tmp_path / "색상.kpg"
    destination(monkeypatch, dest)
    gui.a_save.trigger()
    gui.session.close()
    gui.open_path(dest)
    idle(gui)
    assert gui.elevation.isChecked() and (gui.cloud._colors == expected).all()
    gui.elevation.click()
    assert (gui.cloud._colors != expected).any()


def test_save_copy_clears_only_own_recovery(gui, site, monkeypatch):
    path = new_project(gui, site, monkeypatch)
    gui.a_save.trigger()
    before = path.read_bytes()
    gui.workers.setValue(2)
    gui.session.autosave()
    backup = gui.session.file.backup
    assert backup.exists()
    destination(monkeypatch, site.base / "복제.kpg")
    gui.a_save_as.trigger()
    assert gui.session.file.path.name == "복제.kpg" and not backup.exists()
    assert path.read_bytes() == before


def test_broken_backup_cannot_be_overwritten(gui, site, monkeypatch):
    path = new_project(gui, site, monkeypatch)
    gui.session.close()
    before = path.read_bytes()
    backup = ProjectFile(path).backup
    backup.write_bytes(b"corrupt")
    gui.open_path(path)
    idle(gui)
    assert gui.errors and gui.session.file is None and gui.data.path == site.photos
    gui.resolution.setValue(3)
    gui.session.autosave()
    destination(monkeypatch, site.base / "재저장.kpg")
    gui.a_save.trigger()
    assert (site.base / "재저장.kpg").exists()
    assert path.read_bytes() == before and backup.read_bytes() == b"corrupt"


def test_remove_from_project_preserves_files(gui, site, monkeypatch):
    path = new_project(gui, site, monkeypatch)
    sources = {p: p.read_bytes() for p in engine.photo_files(site.photos)}
    gui.process_into(site.base / "출력")
    idle(gui)
    cloud = gui.data.cloud_file
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    gui.a_remove.trigger()
    idle(gui)
    assert gui.data.path == site.photos and cloud.exists()
    gui.a_remove.trigger()
    assert gui.data is None and gui.session.current is None
    gui.session.close()
    assert all(p.read_bytes() == raw for p, raw in sources.items())
    assert json.loads(path.read_text(encoding="utf-8"))["entries"] == []
