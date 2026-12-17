"""횡단 사용자요소가 계산에 들어가지 않고 설계판·공종판과 도면을 따라가는지 확인한다."""
from copy import deepcopy

import ezdxf
import pytest

from kpg import design_history, road_mass, road_plot
from kpg.ground_update import plan_update
from kpg.report import sha256
from kpg.section_lines import attach_lines, replace_lines
from test_design_132 import app
from test_design_134 import road
from test_design_139 import saved

pytestmark = pytest.mark.unit

LINES = [[[-1., 29.5], [2., 29.5]]]


def test_lines_on_saved_cross_and_mass(road, tmp_path):
    original = road.preview(road.initial)
    state = replace_lines(road.initial, original["sections"][1], LINES)
    folder, _ = road.save(state, tmp_path)
    path = folder/"history.json"
    _, _, restored, *_ = design_history.open_folder(folder)
    assert restored["cut_m3"] == original["cut_m3"] == 120
    assert "section_lines" not in road.initial.project
    assert [r.get("cad_lines") for r in restored["sections"]] == [None, LINES, None]
    assert "section_lines" not in replace_lines(state, restored["sections"][1], []).project
    mass = road_mass.from_history(folder, sha256(path))
    for src in (saved(path), saved(mass/"input/project.json")):
        assert src.rows[1]["area_m2"]["soil"] == 6
        for cfg in (road_plot.Options(), road_plot.Options(first=1, last=1)):
            output, log = src.publish(tmp_path/"도면", {"횡단면도": cfg})
            at = next(p for p in log["drawings"]["횡단면도"]["positions"] if p["station"] == 10)
            d = ezdxf.readfile(output/"횡단면도.dxf")
            line, = d.modelspace().query('LINE[layer=="사용자요소"]')
            assert line.dxf.start.x == pytest.approx(at["center_x"]-10)
            assert line.dxf.end.x == pytest.approx(at["center_x"]+20)
            assert line.dxf.start.y == line.dxf.end.y == pytest.approx(at["ground_y"]-5)
        assert not src.draw("횡단면도", road_plot.Options(ground_only=True)).space.query('LINE[layer=="사용자요소"]')


@pytest.mark.parametrize("bad", [[], [[0, 0]], [[[0, 1], [0, 1]]], [[[0, 2], [True, 1]]],
                                 [[[0, float("nan")], [1, 1]]]])
def test_reject_invalid_line(road, bad):
    rows = road.preview(road.initial)["sections"]
    state = replace_lines(road.initial, rows[1], LINES)
    state.project["section_lines"][0]["lines"] = bad
    with pytest.raises(ValueError, match="보조선"):
        road.preview(state)


def test_lines_follow_face_and_protect_station(road):
    before = dict(station_m=13, face="before")
    after = dict(station_m=13, face="after")
    state = replace_lines(road.initial, after, LINES)
    attach_lines(state.project, [before, after])
    assert "cad_lines" not in before and after["cad_lines"] == LINES
    with pytest.raises(ValueError, match="13 m"):
        road.preview(state)
    state = deepcopy(road.initial)
    state.project["additional_stations_m"] = [13]
    rows = road.preview(state)["sections"]
    changed = replace_lines(state, rows[2], LINES)
    with pytest.raises(ValueError, match="13 m.*보조선"):
        plan_update(changed, rows, road.line, 10, regenerate=True)
    kept, _ = plan_update(changed, rows, road.line, 10, regenerate=False)
    assert road.preview(kept)["sections"][2]["cad_lines"] == LINES


def test_section_commands(app, road, tmp_path, monkeypatch):
    from kpg.design_editor import DesignEditor
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    monkeypatch.setattr("kpg.design_backup.location", lambda: tmp_path/"복구")
    ed = DesignEditor()
    ed._mount(road)
    ed.show()
    ed.select(1)
    bar, view = ed.road_bar, ed.views
    bar.show_view(2)
    app.processEvents()

    def ready():
        for _ in range(1600):
            if ed.record and not ed.timer.isActive() and not ed.job:
                app.processEvents()
                return
            QTest.qWait(10)
        pytest.fail(ed.notice.text())

    def command(name):
        bar.show_cad()
        bar.start_cad(name)
        assert view.cad.command == name

    def click(x, y):
        QTest.mouseClick(view, Qt.LeftButton, pos=view._plot(2).point(x, y).toPoint())

    def key(k):
        QTest.keyClick(view, k)

    command("line")
    click(-1, 29.5)
    click(1, 29.5)
    key(Qt.Key_Escape)
    assert not bar.cad_menu.isVisible() and ed.state == road.initial
    command("line")
    click(-1, 29.5)
    click(1, 29.5)
    click(2, 29.3)
    key(Qt.Key_U)
    key(Qt.Key_Return)
    ready()
    assert len(view._row["cad_lines"]) == 1
    for action in ("move", "copy"):
        command(action)
        click(0, 29.5 if action == "move" else 29.7)
        key(Qt.Key_Return)
        click(0, 29.5)
        click(0, 29.7)
        ready()
    a, b = view._row["cad_lines"]
    assert a[0][1] == pytest.approx(29.7, abs=.02)
    assert b[0][1] == pytest.approx(29.9, abs=.02)
    assert ed.record["cut_m3"] == 120
    ed.undo()
    ready()
    assert len(view._row["cad_lines"]) == 1
    ed.redo()
    ready()
    ed.select(2)
    assert "cad_lines" not in view._row
    ed.select(1)
    command("distance")
    click(-3, 29)
    click(3, 29)
    assert "6.000 m" in ed.notice.text()
    bar.plan_only.trigger()
    click(3, 29)
    click(2.5, 29)
    ready()
    assert ed.record["cut_m3"] == pytest.approx(115, abs=.1)
    assert view._row["cad_lines"] == [a, b]
    bar.plan_only.trigger()
    click(view._row["right_width_m"], 29)
    QTest.keyClicks(view, "0")
    key(Qt.Key_Return)
    assert view.cad.command == "width"
    key(Qt.Key_Backspace)
    QTest.keyClicks(view, "2.375")
    key(Qt.Key_Return)
    ready()
    assert view._row["right_width_m"] == 2.375
    assert ed.record["cut_m3"] == pytest.approx(113.75)
    ed.saved = ed.state
    ed.close()
