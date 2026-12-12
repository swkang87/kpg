import json
from types import SimpleNamespace

import pytest

from kpg import engine, process_monitor as monitor
from kpg.config import InputError


def test_ignore_repeated_and_missing_stage_clock(monkeypatch):
    clock = SimpleNamespace(monotonic=lambda: now)
    monkeypatch.setattr(monitor, "time", clock)
    updates = []
    m = monitor.Monitor(3., updates.append)
    now = 13.
    assert m.observe("[INFO] Running opensfm stage")
    assert not m.observe("Finished opensfm stage")
    now = 33.
    assert m.observe("[INFO] Running openmvs stage")
    assert not m.observe("[INFO] Running openmvs stage")
    assert not m.observe("[INFO] Running opensfm stage")
    assert len(updates) == 3 and updates[-1].estimate == 80
    assert "00:01:10" in updates[-1].display(43.)
    assert "예상 초과" in updates[-1].display(123.)
    assert monitor.duration(86401) == "24:00:01"
    m.finish(120.)
    assert [v["duration_s"] for v in m.rows] == [10, 20, 90]
    missing = []
    m = monitor.Monitor(3., missing.append)
    assert m.observe("Running openmvs stage")
    assert missing[-1].estimate is None


@pytest.mark.parametrize(("line", "hint"), [
    ("Docker daemon", "Docker Desktop"), ("No space left on device", "디스크"), ("bad_alloc", "메모리"),
    ("not enough matches", "품질"), ("Mounts denied", "공유"), ("manifest unknown", "네트워크"),
    ("GCP error", "기준점"), ("other", "process.log")])
def test_recommendations(line, hint):
    assert hint in monitor.diagnosis(InputError("처리 실패"), ["log", line])


def test_stage_record_and_failure(site, monkeypatch):
    pytest.importorskip("rasterio")
    def crash(project, options, mode, emit, cancel):
        emit("Running opensfm stage")
        stages = json.loads((project/"process.json").read_text(encoding="utf-8"))["stages"]
        assert stages[-1]["step"] == "opensfm"
        emit("no space left on device")
        raise InputError("ODX 종료")
    monkeypatch.setattr(engine, "_docker", crash)
    output = site.base / "기록"
    updates = []
    with pytest.raises(InputError, match="ODX 종료"):
        engine.process(site.photos, output, progress=updates.append)
    record = json.loads(next(output.glob("*/process.json")).read_text(encoding="utf-8"))
    assert record["status"] == "failed" and "디스크" in record["suggestion"]
    assert record["error"] == "ODX 종료"
    assert len(updates) == 2 and sum(r["duration_s"] for r in record["stages"]) == pytest.approx(record["duration_s"])


def test_photo_retry_ui(site, monkeypatch):
    pytest.importorskip("PySide6")
    pytest.importorskip("rasterio")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from test_desktop import idle, fake_engine
    from kpg.desktop import Window
    def stop(project, options, mode, emit, cancel):
        emit("Running opensfm stage")
        raise InputError("out of memory")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    window = Window()
    errors = []
    monkeypatch.setattr(window, "_error", errors.append)
    window.show()
    try:
        window.open_path(site.photos)
        idle(window)
        assert not window.a_retry.isEnabled()
        monkeypatch.setattr(engine, "_docker", stop)
        root = site.base/"실행 기록"
        window.process_into(root)
        idle(window)
        old, = root.iterdir()
        before = (old/"process.json").read_bytes()
        assert window.a_retry.isEnabled() and "메모리" in errors[0]
        monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.No)
        window.a_retry.trigger()
        assert not window.job
        monkeypatch.setattr(engine, "_docker", fake_engine)
        monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
        window.a_retry.trigger()
        idle(window)
        assert len(errors) == 1 and window.data.info["status"] == "success"
        assert (old/"process.json").read_bytes() == before and len(list(root.iterdir())) == 2
        assert not window.a_retry.isEnabled() and not window.timer.isActive()
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def test_log_cannot_rewind_stage():
    pytest.importorskip("PySide6")
    from kpg.desktop import Window
    calls = []
    mock = SimpleNamespace(processing=True, current_update=object(), console=SimpleNamespace(appendPlainText=calls.append),
                           field=False, reading=False, _stage=calls.append, status=SimpleNamespace(setText=calls.append))
    line = "[INFO] Running opensfm stage"
    Window._log(mock, line)
    assert calls == [line]
