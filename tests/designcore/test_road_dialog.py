"""도로 검토창에서 합성 예제 실행, 결과 열기와 결측 시 미발행을 확인한다."""
import json
from pathlib import Path
import shutil
import time

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from PySide6.QtCore import QEvent, QSettings
from PySide6.QtWidgets import QApplication

from kpg import design_road_dialog as road
from kpg.desktop import Window, apply_style


@pytest.fixture
def dialog(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    apply_style(app)
    view = road.RoadDialog()
    view.show()
    app.processEvents()
    yield view
    if view.job:
        view.job.wait()
        app.processEvents()
    view.close()
    view.deleteLater()
    app.sendPostedEvents(view, QEvent.Type.DeferredDelete)


def finish(view):
    deadline = time.monotonic() + 45
    while view.job and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(.01)
    assert not view.job and view.calculate.isEnabled()
    QApplication.processEvents()


def test_menu_and_portable_sample(dialog, monkeypatch, tmp_path):
    assert road._example().is_file()
    monkeypatch.setattr(road, "__file__", str(tmp_path / "runtime/kpg/design_road_dialog.py"))
    assert road._example() == tmp_path / "examples/design/road.json"
    dialog.demo.click()
    assert "찾을 수 없습니다" in dialog.notice.text()
    win = Window(QSettings(str(tmp_path / "환경.ini"), QSettings.IniFormat))
    try:
        assert win.a_road in win.field_menu.actions()
        calls = []
        monkeypatch.setattr(road, "launch", calls.append)
        win.a_road.trigger()
        assert calls == [win]
    finally:
        win.close()
        win.deleteLater()
        QApplication.sendPostedEvents(win, QEvent.Type.DeferredDelete)


def test_sample_async_result_preview_and_open_files(dialog, tmp_path, monkeypatch):
    dialog.demo.click()
    assert Path(dialog.project.text()) == road._example()
    dialog.output.setText(str(tmp_path / "도로 결과"))
    dialog.calculate.click()
    assert dialog.job and not dialog.calculate.isEnabled() and not dialog.form.isEnabled()
    dialog.reject()
    assert dialog.isVisible()
    finish(dialog)
    folder = dialog.folder
    assert folder and folder.is_dir(), dialog.notice.text()
    record = json.loads((folder / "road.json").read_bytes())
    assert record["quantity_complete"]
    assert f'{record["summaries"][0]["cut_m3"]:,.3f}' in dialog.notice.text()
    assert not dialog.preview.pixmap().isNull() and dialog.scroll.isVisible()
    assert dialog.scroll.verticalScrollBar().maximum() > 0
    opened = []
    monkeypatch.setattr(road.QDesktopServices, "openUrl",
                        lambda url: opened.append(Path(url.toLocalFile())) or True)
    for name, button in dialog.files.items():
        assert button.isEnabled()
        button.click()
        assert opened[-1] == folder / name
    dialog.output.clear()
    assert dialog.folder is None and not dialog.scroll.isVisible()
    assert all(not item.isEnabled() for item in dialog.files.values())


def test_missing_terrain_withholds_excel(dialog, tmp_path):
    original = road._example()
    root = tmp_path / "결측 시험"
    root.mkdir()
    data = json.loads(original.read_bytes())
    for field in ("terrain", "alignment"):
        shutil.copy(original.parent / data[field]["path"], root)
    data["templates"]["확폭"]["right"]["width_m"] = 12
    path = root / "검토.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    dialog.project.setText(str(path))
    dialog.output.setText(str(tmp_path))
    dialog.calculate.click()
    finish(dialog)
    assert dialog.folder, dialog.notice.text()
    assert "미산정" in dialog.notice.text() and "STA" in dialog.notice.text()
    assert not (dialog.folder / "earthwork.xlsx").exists()
    assert not dialog.files["earthwork.xlsx"].isEnabled()
    assert dialog.files["road.dxf"].isEnabled() and dialog.scroll.isVisible()


def test_bad_json_recovers_without_results(dialog, tmp_path):
    dialog.calculate.click()
    assert not dialog.job and "JSON" in dialog.notice.text()
    path = tmp_path / "잘못된 설정.json"
    path.write_text("{}", encoding="utf-8")
    dialog.project.setText(str(path))
    dialog.calculate.click()
    assert not dialog.job and "폴더" in dialog.notice.text()
    dialog.output.setText(str(tmp_path))
    dialog.calculate.click()
    finish(dialog)
    assert "실패" in dialog.notice.text() and dialog.form.isEnabled()
    assert not dialog.folder and not dialog.files[""].isEnabled()


def test_detail_demo_and_overlay_switch(dialog, tmp_path):
    dialog.detail.click()
    source = Path(dialog.project.text())
    assert source.name == "road_detail.json"
    data = json.loads(source.read_bytes())
    for key in ("terrain", "alignment"):
        shutil.copy(source.parent / data[key]["path"], tmp_path)
    data["reference"] = dict(path="기준.csv")
    (tmp_path / "기준.csv").write_text(
        "alignment_id,station_id,station_m,face,station_label,line_role,point_seq,offset_m,elevation_m\n"
        "본선,S1,0,single,시점,ground,1,-4,50\n본선,S1,0,single,시점,ground,2,4,50\n", encoding="utf8")
    project = tmp_path / "검토.json"
    project.write_text(json.dumps(data), encoding="utf8")
    dialog.project.setText(str(project))
    dialog.output.setText(str(tmp_path))
    dialog.calculate.click()
    finish(dialog)
    assert dialog.items.isVisible() and dialog.view.isVisible(), dialog.notice.text()
    assert "독립 검증" in dialog.notice.text()
    dialog.view.click()
    assert dialog.overlay and not dialog.pixmap.isNull()
    dialog.view.click()
    assert not dialog.overlay and not dialog.pixmap.isNull()
    dialog.demo.click()
    assert not dialog.extras.isVisible()
