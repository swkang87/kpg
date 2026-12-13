"""도로 도서의 세 도면에서 같은 단면을 찾고 새 판과 원본 파일을 구별한다."""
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

from kpg import road_sheets_dialog as ui
from kpg.desktop import Window

pytestmark = pytest.mark.unit


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def _wait(view):
    end = monotonic() + 10
    while view.job and monotonic() < end:
        QApplication.processEvents()
        sleep(.005)
    assert view.job is None
    QApplication.processEvents()


@pytest.fixture
def view(app, tmp_path):
    window = ui.RoadSheetsDialog()
    window.show()
    window.output.setText(str(tmp_path / "검토 사본"))
    app.processEvents()
    yield window
    _wait(window)
    window.close()
    window.deleteLater()
    app.sendPostedEvents(window, QEvent.Type.DeferredDelete)


def test_menu(app, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(ui, "launch", opened.append)
    win = Window(settings=QSettings(str(tmp_path / "환경.ini"), QSettings.IniFormat))
    try:
        assert win.a_road_sheets in win.field_menu.actions()
        win.a_road_sheets.trigger()
        win.job = object()
        win.a_road_sheets.trigger()
        assert opened == [win]
    finally:
        win.job = None
        win.close()
        win.deleteLater()
        app.sendPostedEvents(win, QEvent.Type.DeferredDelete)


def _draw(folder):
    for kind, names in (("plan", ["plan_001"]), ("profile", ["profile_001", "profile_002"]),
                        ("sections", ["sheet-001", "sheet-002"])):
        path = folder / kind
        path.mkdir(parents=True)
        for name in names:
            Image.new("RGB", (420, 297), "white").save(path / (name + ".png"))
        for suffix in (".pdf", ".dxf"):
            (path / (("sheets" if kind == "sections" else kind) + suffix)).touch()
    (folder / "plan_world.dxf").touch()
    (folder / "stations.csv").touch()
    (folder / "changes.csv").touch()
    stations = [dict(sheet_id=f"S{i:04}", sheet_label="10 m " + side, ground_z_m=12., design_z_m=12.1,
                     plan_pages=["plan_001"], profile_pages=[f"profile_{i:03}"], section_page=f"sheet-{i:03}.png")
                for i, side in enumerate(("직전", "직후"), 1)]
    stations[0]["ground_z_m"] = None
    changes = [dict(sheet_id="S0002", sheet_label="10 m 직후", status="변경", reason="계획고", pages="종단 002", delta_fill_m3=-1.25),
               dict(sheet_id="", sheet_label="20 m", status="삭제", reason="이전 판에만 있음", pages="종단 003")]
    return folder, dict(previous_sha256="a"*64, plan_pages=[dict(preview="plan_001.png")], stations=stations, changes=changes,
                        profile_pages=[dict(preview="profile_001.png"), dict(preview="profile_002.png")],
                        section_pages=["sheet-001.png", "sheet-002.png"], issues=["수록 장 확인"])


def test_generate_and_follow_face(view, tmp_path, monkeypatch):
    gate = Event()
    calls, opened = [], []

    def worker(*paths):
        calls.append((paths, get_ident()))
        assert gate.wait(5)
        return _draw(paths[1] / "도로 도면")

    monkeypatch.setattr(ui, "_run", worker)
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())) or True)
    view.example.click()
    assert Path(view.source.text()).name == "trial_road.json"
    view.advanced.click()
    assert view.template.isVisible()
    for name, field in (("history", view.source), ("평면", view.template),
                        ("road_sheets", view.previous), ("횡단", view.section_template)):
        path = tmp_path / (name + ".json")
        path.touch()
        field.setText(str(path))
    try:
        view.generate.click()
        view.close()
        view.start()
        assert view.isVisible() and not view.inputs.isEnabled() and view.job
    finally:
        gate.set()
    _wait(view)
    (paths, tid), = calls
    assert tid != get_ident() and view.inputs.isEnabled()
    assert [p.stem for p in paths] == ["history", "검토 사본", "평면", "road_sheets", "횡단"]
    assert view.page.currentData() == "plan_001" and view.model.rows[0]["ground_z_m"] == "미산정"
    view.files["pdf"].click()
    view.table.selectRow(1)
    view.tabs.setCurrentIndex(1)
    assert view.page.currentData() == "profile_002"
    view.files["dxf"].click()
    view.preview.zoom(2)
    assert view.preview.view_state()["zoom"] == 2
    view.tabs.setCurrentIndex(2)
    assert view.page.currentData() == "sheet-002" and view.preview.view_state()["zoom"] == 1
    view.page.setCurrentIndex(0)
    assert view.table.currentIndex().row() == 0
    view.filter.setCurrentIndex(1)
    assert view.page.currentData() == "sheet-002" and "계획고" in view.detail.toPlainText()
    assert "구간 성토 -1.250 ㎥" in view.detail.toPlainText()
    view.files["stations.csv"].click()
    assert opened.pop() == view.folder / "changes.csv"
    view.table.selectRow(1)
    assert view.page.currentData() == "sheet-002" and "이전 판" in view.detail.toPlainText()
    view.filter.setCurrentIndex(2)
    assert view.detail.toPlainText() == "수록 장 확인"
    for key in ("pdf", "plan_world.dxf", "stations.csv", ""):
        view.files[key].click()
    assert opened == [view.folder / name for name in ("plan/plan.pdf", "profile/profile.dxf",
                                                      "sections/sheets.pdf", "plan_world.dxf", "stations.csv", "")]
    (view.folder / "sections/sheets.pdf").unlink()
    view.files["pdf"].click()
    assert len(opened) == 6 and "결과 파일" in view.status.text()
    view.previous.clear()
    assert not view.folder and not view.preview.view_state() and not view.model.rowCount()
    assert not any(item.isEnabled() for item in view.files.values())


def test_invalid_or_failed_input(view, tmp_path, monkeypatch):
    def fail(*args):
        raise ValueError("이전 판의 설계 과업이 다릅니다.")

    monkeypatch.setattr(ui, "_run", fail)
    view.start()
    assert "도로 설계" in view.status.text() and not view.job
    view.example.click()
    view.previous.setText(str(tmp_path / "미지정.json"))
    view.start()
    assert "이전 판" in view.status.text() and not view.job
    view.previous.clear()
    view.start()
    _wait(view)
    assert "설계 과업" in view.status.text() and not view.folder and view.inputs.isEnabled()


def test_target_tracks_sheet_anchor_and_section_without_editing_png(view, tmp_path):
    folder, data = _draw(tmp_path / "위치 표시")
    image = folder / "plan/plan_001.png"
    original = image.read_bytes()
    data["plan_pages"][0].update(width_mm=420, height_mm=297, anchors=[
        dict(station="S0001", paper_x_mm=84, paper_y_mm=198),
        dict(station="S0002", paper_x_mm=210, paper_y_mm=99)])
    data["profile_pages"][1].update(width_mm=420, height_mm=297, anchors=[
        dict(station="S0002", paper_x_mm=315, paper_y_mm=148.5)])
    data["stations"][1]["section_box"] = [.1, .4, .4, .6]
    view.display(folder, data)
    assert view.preview.target == pytest.approx((.2, 1/3, 0, 0))
    view.table.selectRow(1)
    assert view.preview.target == pytest.approx((.5, 2/3, 0, 0))
    marked = view.preview.grab().toImage()
    view.highlight.click()
    assert marked != view.preview.grab().toImage() and image.read_bytes() == original
    view.highlight.click()
    view.tabs.setCurrentIndex(1)
    assert view.preview.target == (.75, .5, 0., 0.)
    view.locate.click()
    assert view.preview.view_state() == dict(x=.75, y=.5, zoom=3.5)
    view.tabs.setCurrentIndex(2)
    assert view.preview.target == pytest.approx((.1, .4, .3, .2))
    view.locate.click()
    assert view.preview.view_state() == pytest.approx(dict(x=.25, y=.5, zoom=3.1))
    view.table.clearSelection()
    assert not view.preview.target and not view.locate.isEnabled()
    view.filter.setCurrentIndex(1)
    assert view.preview.target
    view.table.selectRow(1)
    assert not view.preview.target
    view.filter.setCurrentIndex(2)
    assert not view.preview.target
