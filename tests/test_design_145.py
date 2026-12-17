"""설계 연결의 좌표·면 구분, 편집 취소, 수량 미리보기와 사본 재개."""
from copy import deepcopy
from dataclasses import replace

import pytest

from kpg import cad_design as link
from kpg.cad_drawing import Drawing, Shape
from kpg.design_history import open_folder
from test_design_132 import app
from test_design_134 import road

pytestmark = pytest.mark.unit


def section(road):
    return road.preview(road.initial)["sections"][1]


@pytest.mark.parametrize("kind", ["plan", "profile", "section"])
def test_exchange(road, tmp_path, kind):
    state, row = road.initial, section(road)
    src = link.extract(state, row, kind)
    drawing = Drawing(src.save_copy(tmp_path/"연결.dxf"))
    assert drawing.units == 6
    if kind == "section":
        assert len(drawing.objects) == 2
        with pytest.raises(ValueError, match="참조"):
            link.proposed(state, row, kind, drawing, {1})
        drawing.change(drawing.objects+(Shape("LINE", ((-2, 29.4), (2, 29.4))),))
        new = link.proposed(state, row, kind, drawing, {2})
        assert "section_lines" not in state.project
        with pytest.raises(ValueError, match="측점"):
            link.proposed(state, dict(row, face="after"), kind, drawing, {2})
    else:
        before = drawing.objects[0]
        points = tuple((x, y+.1) for x, y in before.points)
        drawing.change([replace(before, points=points)])
        new = link.proposed(state, row, kind, drawing, {0})
        assert link.control_points(state, kind) == before.points
        assert link.control_points(new, kind) == points
    folder, _ = road.save(new, tmp_path)
    _, restored, record, *_ = open_folder(folder)
    assert record["cut_m3"] == pytest.approx(108 if kind == "profile" else 120)
    if kind == "section":
        assert [bool(r.get("cad_lines")) for r in record["sections"]] == [False, True, False]
    else:
        assert link.control_points(restored, kind) == points


def test_guards(road):
    state, row = road.initial, section(road)
    d = link.extract(state, row, "profile")
    with pytest.raises(ValueError, match="하나"):
        link.proposed(state, row, "profile", d, set())
    with pytest.raises(ValueError, match="좌표 기준"):
        link.proposed(state, row, "plan", d, {0})
    d.change((Shape("LINE", ((1, 29), (20, 29))),))
    with pytest.raises(ValueError, match="누가거리"):
        link.proposed(state, row, "profile", d, {0})
    d.units = 0
    with pytest.raises(ValueError, match="단위"):
        link.proposed(state, row, "profile", d, {0})
    copy = deepcopy(state)
    plan = link.extract(state, row, "plan")
    plan.change((Shape("LINE", ((20, 0), (0, 0))),))
    with pytest.raises(ValueError, match="진행 방향"):
        link.proposed(state, row, "plan", plan, {0})
    copy.project["profile"][0]["curve_length_m"] = 15
    with pytest.raises(ValueError, match="종곡선"):
        link.extract(copy, row, "profile")


def test_review_cancel_apply_and_undo(app, road, monkeypatch, tmp_path):
    from kpg.design_editor import DesignEditor
    from kpg.cad_window import CadWindow
    import time
    monkeypatch.setattr("kpg.design_backup.location", lambda: tmp_path/"복구")
    ed = DesignEditor()
    ed._mount(road)
    ed.select(1)
    initial = ed.selected_key
    win = CadWindow(ed, editor=ed)
    win.domain.setCurrentIndex(1)
    win.from_design()
    v = win.view
    v.model.change((Shape("LINE", ((0, 29.1), (20, 29.1))),))
    v.selected = {0}
    reviews = []
    monkeypatch.setattr(win, "confirm", lambda text: reviews.append(text))
    win.to_design()
    assert reviews and "120.000 → 108.000" in reviews[0]
    assert ed.state == road.initial and v.selected == {0}
    monkeypatch.setattr(win, "confirm", lambda text: True)
    win.to_design()
    def wait():
        deadline = time.monotonic()+45
        while ed.timer.isActive() or ed.job or ed.pending:
            app.processEvents()
            time.sleep(.01)
            assert time.monotonic() < deadline
        assert ed.record is not None
        assert ed.selected_key == initial
    wait()
    assert ed.record["cut_m3"] == pytest.approx(108)
    ed.undo()
    wait()
    assert ed.record["cut_m3"] == 120
    win.deleteLater()
    ed.deleteLater()
