"""데스크톱의 현황 도형 선택, 작도, 비동기 재계산, 사본 발행."""
from threading import Event, get_ident
from time import monotonic, sleep

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from PySide6.QtCore import QEvent, QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kpg import plan_dialog as ui
from kpg.desktop import Window

pytestmark = pytest.mark.unit


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def wait(view, until=None):
    end = monotonic()+15
    while monotonic() < end:
        QApplication.processEvents()
        if (until() if until else not view.job and not view.timer.isActive()):
            return
        sleep(.005)
    pytest.fail(view.message.text())


@pytest.fixture
def view(app):
    dlg = ui.PlanDialog()
    dlg.show()
    dlg.example()
    wait(dlg)
    assert dlg.result, dlg.message.text()
    yield dlg
    wait(dlg)
    dlg.close()
    dlg.deleteLater()
    app.sendPostedEvents(dlg, QEvent.Type.DeferredDelete)


def test_menu(app, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(ui, "launch", seen.append)
    window = Window(settings=QSettings(str(tmp_path/"환경.ini"), QSettings.IniFormat))
    try:
        assert window.a_plan in window.field_menu.actions()
        window.a_plan.trigger()
        window.job = object()
        window.a_plan.trigger()
        assert seen == [window]
    finally:
        window.job = None
        window.close()
        window.deleteLater()
        app.sendPostedEvents(window, QEvent.Type.DeferredDelete)


def test_layers_hide_vs_ignore(view):
    assert view.hits.rowCount() == 5 and view.save.isEnabled()
    view.hits.setCurrentCell(0, 0)
    assert view.canvas.focus
    QTest.mouseClick(view.canvas, Qt.RightButton)
    assert view.canvas.focus is None
    table = view.layers
    i = next(i for i in range(table.rowCount()) if table.item(i, 1).text() == "건축물")
    table.item(i, 0).setCheckState(Qt.Unchecked)
    assert "건축물" in view.canvas.hidden and view.hits.rowCount() == 5
    table.cellWidget(i, 2).setCurrentIndex(0)
    assert not view.save.isEnabled()
    wait(view)
    assert view.hits.rowCount() == 3
    assert all(c["role"] != "건물" for c in view.result.conflicts)


def test_pick_draw_snap_and_undo(view):
    c = view.canvas
    view.clear.click()
    QTest.mouseClick(c, Qt.LeftButton, pos=c.screen((50, 0)).toPoint())
    wait(view)
    assert len(view.spec["axis"]["handles"]) == 1 and view.result
    view.modes["draw"].click()
    for point in ((0, 0), (100, 0)):
        pos = c.screen(point).toPoint()+QPoint(1, 2)
        QTest.mouseMove(c, pos)
        QTest.mouseClick(c, Qt.LeftButton, pos=pos)
    wait(view)
    assert view.spec["axis"]["points"] == [[0., 0.], [100., 0.]]
    assert view.hits.rowCount() == 5
    view.undo.click()
    wait(view)
    assert view.result is None and not view.save.isEnabled()
    view.snap.setChecked(False)
    QTest.mouseClick(c, Qt.LeftButton, pos=c.screen((90, 0)).toPoint()+QPoint(1, 3))
    wait(view)
    assert view.result and c.points[-1][1] != 0
    view.modes["select"].click()
    wait(view)
    assert view.result and "handles" in view.spec["axis"]


def test_stale_preview_never_overwrites(view, monkeypatch):
    started, release = Event(), Event()
    calls, original, gui = [], ui.review, get_ident()

    def delayed(*args):
        calls.append((get_ident(), args[1]["width"]["side"]))
        started.set()
        assert release.wait(10)
        return original(*args)

    monkeypatch.setattr(ui, "review", delayed)
    view.side.setCurrentIndex(1)
    try:
        wait(view, started.is_set)
        view.side.setCurrentIndex(2)
        assert not view.save.isEnabled() and view.canvas.result is None
        view.reject()
        assert view.isVisible()
    finally:
        release.set()
    wait(view)
    assert [s for _, s in calls] == ["left", "right"] and all(t != gui for t, _ in calls)
    assert view.result.layout.rows[0]["right_width_m"] == 4.5 and view.hits.rowCount() == 3
    view.target.setText("2")
    wait(view)
    assert not view.save.isEnabled() and view.hits.rowCount() == 0 and view.canvas.result is None


def test_reopen_and_link(view, tmp_path, monkeypatch):
    view.section.setChecked(True)
    wait(view)
    assert view.result.layout.cut_m3 == pytest.approx(114.91305948, abs=1e-7)
    view.write(tmp_path/"한글 폴더")
    wait(view)
    assert view.edit.isEnabled() and view.open_folder.isEnabled(), view.message.text()
    assert view.mass.isEnabled()
    linked = []
    monkeypatch.setattr(view, "_continue_mass", linked.append)
    view.mass.click()
    wait(view)
    assert len(linked) == 1 and linked[0].checks[0]["left_m"] == 3
    result = view.folder
    view.load(result/"plan.json")
    wait(view)
    assert view.result and view.section.isChecked() and view.folder is None
    monkeypatch.setattr(ui.QFileDialog, "getOpenFileName", lambda *args: (str(result/"road.json"), ""))
    view._link()
    wait(view)
    assert view.mode == "road" and not view.params.isEnabled() and view.result
    view.write(tmp_path)
    wait(view)
    assert not view.edit.isEnabled() and not view.mass.isEnabled() and view.open_dxf.isEnabled()
    link = view.folder
    view.load(link/"plan.json")
    wait(view)
    assert view.mode == "road" and view.result and view.digest
    view.load(result/"base.dxf")
    wait(view)
    assert not view.unit.isChecked() and not view.result and not view.crs.text()
    assert all(not f.text() for f in view.section_fields.values())
    view.unit.setChecked(True)
    view.crs.setText("도면 기준 좌표")
    view.layer.setCurrentIndex(view.layer.findData("기존 중심"))
    view.left.setText("2")
    view.right.setText("3")
    wait(view)
    assert view.result and "미지정" in view.result.issues[0]
