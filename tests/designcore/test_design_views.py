"""합성 단면과 Qt 마우스로 세 화면의 같은 측점 선택, 드래그와 취소를 확인한다."""
from copy import deepcopy

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kpg.design_views import DesignViews


def _example():
    sections = []
    e, n = 430000, 250000
    for s, face in [(0, "single"), (50, "before"), (50, "after"), (100, "single")]:
        z = 33 if s == 50 else 32
        right = 4 if face == "after" else 3
        ground = [[-4, 32.5], [0, 32.3], [0, 32.7], [4, 32.5]]
        sections.append(dict(station_m=s, face=face, e_m=e+s, n_m=n, right_e=0, right_n=-1,
                             ground_z_m=32.3, design_z_m=z, ground=ground, stripped=ground,
                             surface=[[-3, z-.1], [0, z], [right, z-.1]],
                             design=[[-4, z-.4], [0, z-.3], [4, z-.4]]))
    record = {"sections": sections, "plan_xy": [[e, n], [e+100, n]]}
    alignment = {"ips": [{"e_m": e, "n_m": n}, {"e_m": e+100, "n_m": n}]}
    project = {"profile": [{"station_m": 0, "elevation_m": 32},
                           {"station_m": 50, "elevation_m": 34, "curve_length_m": 100},
                           {"station_m": 100, "elevation_m": 32}]}
    return record, alignment, project


@pytest.fixture
def view(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    v = DesignViews()
    v.resize(620, 560)
    v.show()
    v.set_data(*_example(), 0)
    app.processEvents()
    yield v
    v.close()
    v.deleteLater()
    app.sendPostedEvents(v, QEvent.DeferredDelete)


def _anchor(view, i, key):
    return view._plot(i).point(*dict(view._anchors(i))[key]).toPoint()


def _drag(view, start, delta, check=None):
    QTest.mousePress(view, Qt.LeftButton, pos=start)
    QTest.mouseMove(view, start+delta)
    QApplication.processEvents()
    if check:
        check()
    QTest.mouseRelease(view, Qt.LeftButton, pos=start+delta)


def test_click_synchronizes_before_and_after_without_emitting_on_programmatic_change(view):
    chosen = []
    view.stationSelected.connect(chosen.append)
    pos = view._plot(0).point(430050, 250000).toPoint()
    QTest.mouseClick(view, Qt.LeftButton, pos=pos)
    assert chosen == [1] and view._row["face"] == "before"
    assert dict(view._anchors(2))["right"][0] == 3
    QTest.mouseClick(view, Qt.LeftButton, pos=pos)
    assert chosen == [1, 2] and dict(view._anchors(2))["right"][0] == 4
    view.select(2)
    # 종단의 교점 손잡이와 측점이 겹쳐도 이동 없이 클릭하면 선택한다.
    QTest.mouseClick(view, Qt.LeftButton, pos=_anchor(view, 1, 2))
    assert chosen == [1, 2, 3]
    assert view._row["station_m"] == 100


@pytest.mark.parametrize("panel,key,delta", [(0, 0, (12, -8)), (1, 1, (10, 6)),
                                              (2, "left", (-15, 5)), (2, "right", (11, -5))])
def test_drags_request_one_world_change_on_release_only(view, panel, key, delta):
    inputs = _example()
    original = deepcopy(inputs)
    view.set_data(*inputs, 1)
    calls = []
    for signal in (view.ipMoved, view.profileMoved, view.widthMoved, view.stationSelected):
        signal.connect(lambda *args: calls.append(args))

    def pending():
        assert not calls
        assert not view.grab().isNull()

    plot = view._plot(panel)
    x, y = dict(view._anchors(panel))[key]
    _drag(view, _anchor(view, panel, key), QPoint(*delta), pending)
    assert len(calls) == 1
    assert calls[0][0] == key
    if panel == 0:
        assert calls[0][1:] == pytest.approx((x+delta[0]/plot.sx, y-delta[1]/plot.sy))
    if panel == 1:
        # 교점고는 종곡선을 지난 표고 33 m와 다르다.
        assert calls[0][1] == pytest.approx(34-delta[1]/plot.sy)
    if panel == 2:
        assert calls[0][1] == pytest.approx(abs(x+delta[0]/plot.sx))
    assert inputs == original


def test_escape_interrupted_drag_and_crossing_center_do_not_commit(view):
    calls = []
    view.widthMoved.connect(lambda *args: calls.append(args))
    left = _anchor(view, 2, "left")
    _drag(view, left, QPoint(15, 0), lambda: QTest.keyClick(view, Qt.Key_Escape))
    _drag(view, left, QPoint(15, 0), lambda: view.select(2))
    _drag(view, left, _anchor(view, 2, "right")-left)
    _drag(view, left, QPoint(0, 15))
    assert not calls


def test_boundary_dxf_and_read_only_views_do_not_offer_invalid_handles(view):
    record, _, project = _example()
    project["pavement_boundary"] = {"path": "가상.dxf"}
    view.set_data(record, None, project, 1)
    assert not view._anchors(0) and view._anchors(1) and not view._anchors(2)
    view.set_editable(False)
    assert not any(view._anchors(i) for i in range(3))
    view.set_editable(True)
    assert view._anchors(1)


def test_missing_terrain_does_not_bridge_gaps_and_single_station_or_empty_are_safe(view):
    record, alignment, project = _example()
    for row in record["sections"][1:3]:
        row.update(ground=[], stripped=[], ground_z_m=None, issue="지반 결측")
    view.set_data(record, alignment, project, 1)
    assert view._paths[1].isEmpty()
    for width, height in ((900, 820), (620, 560)):
        view.resize(width, height)
        QApplication.processEvents()
        assert view.grab().size().width() >= width
    view.set_data({"sections": record["sections"][:1]}, None, {}, 80)
    assert view._index == 0 and not view.grab().isNull()
    view.clear()
    assert not view._rows and not view.grab().isNull()


def test_curve_uses_vertical_parabola_and_limits_design_line_to_station_range(view):
    record, alignment, project = _example()
    record["sections"] = record["sections"][:3]
    # 실제 측점 뒤로도 여유 접선을 입력하면 끝 교점은 계속 편집할 수 있어야 한다.
    view.set_data(record, alignment, project, 1)
    assert view._paths[2].currentPosition().toTuple() == pytest.approx((50., 33.))
    assert dict(view._anchors(1))[2] == (100, 32)
    assert view._plot(0).sx == view._plot(0).sy


def test_active_handles_keep_preview_when_hovering_and_release_outside_does_nothing(view):
    point = _anchor(view, 0, 0)
    QTest.mouseMove(view, point)
    QApplication.processEvents()
    assert not view.grab().isNull()
    edits = []
    view.ipMoved.connect(lambda *args: edits.append(args))
    _drag(view, point, QPoint(0, 205))
    assert edits == []
