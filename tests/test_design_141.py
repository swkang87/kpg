"""RP식 지반 갱신, 편측 계획, 저장판에서 직접 뽑은 CAD의 수량을 독립 대조한다."""
from copy import deepcopy
import ezdxf
import pytest

from kpg import design_history, road_mass, road_plot
from kpg.design_section import mode, with_edit
from kpg.ground_levels import change_level
from kpg.ground_update import plan_update
from kpg.report import sha256
from test_design_132 import app, road as mass
from test_design_134 import road
from test_design_139 import saved

pytestmark = pytest.mark.unit


def extra(doc):
    state = deepcopy(doc.initial)
    state.project["additional_stations_m"] = [13]
    return change_level(state, doc.preview(state)["sections"][2], 31.)


@pytest.mark.parametrize("regenerate,step,marks", [
    (False, 10, [0, 10, 13, 20]), (True, 10, [0, 10, 20]), (True, 5, [0, 5, 10, 15, 20])])
def test_read_ground(road, tmp_path, regenerate, step, marks):
    source = extra(road)
    rows = road.preview(source)["sections"]
    updated, info = plan_update(source, rows, road.line, step, regenerate=regenerate)
    assert "13 m" in info and "31.000" in info
    assert source.project["ground_levels"][0]["elevation_m"] == 31
    assert source.project["additional_stations_m"] == [13]
    assert "ground_levels" not in updated.project
    folder, _ = road.save(updated, tmp_path)
    _, state, result, *_ = design_history.open_folder(folder)
    assert state.alignment == updated.alignment and "ground_levels" not in state.project
    assert state.project.get("additional_stations_m") == updated.project.get("additional_stations_m")
    assert [r["station_m"] for r in result["sections"]] == marks
    assert all(r["ground_z_m"] == 30 for r in result["sections"])
    assert result["cut_m3"] == 120 and road.preview(source)["cut_m3"] == 150


def test_conflicting_section(road):
    state = extra(road)
    rows = road.preview(state)["sections"]
    changed = with_edit(state, rows[2], {"right_width_m": 2.5})
    with pytest.raises(ValueError, match="13 m.*개별 횡단"):
        plan_update(changed, rows, road.line, 10, regenerate=True)
    same, _ = plan_update(changed, rows, road.line, 10, regenerate=False)
    assert road.preview(same)["sections"][2]["right_width_m"] == 2.5
    for bad in (0, -1, float("inf"), float("nan")):
        with pytest.raises(ValueError, match="간격"):
            plan_update(state, rows, road.line, bad, regenerate=True)


def test_side_lock_slope_and_reopen(road, tmp_path):
    state = deepcopy(road.initial)
    state.project["profile"].insert(1, dict(station_m=10, elevation_m=29.1))
    rows = road.preview(state)["sections"]
    plans = {side: {"mode": "manual"} for side in ("left", "right")}
    locked = with_edit(state, rows[1], {}, planning=plans)
    at = road.preview(locked)["sections"][1]
    with pytest.raises(ValueError, match="우측 수동"):
        with_edit(locked, at, {"right_width_m": 2.5})
    plans["right"] = dict(mode="station", slope=dict(cut_hv=1.2, fill_hv=1.5, max_width_m=6))
    changed = with_edit(locked, at, {"right_width_m": 2.5}, planning=plans)
    folder, _ = road.save(changed, tmp_path)
    _, restored, result, *_ = design_history.open_folder(folder)
    assert restored.project["section_edits"] == changed.project["section_edits"]
    assert result["cut_m3"] == pytest.approx(114.36)
    old, mid, end = result["sections"]
    assert (mode(mid, "left"), mode(mid, "right")) == ("manual", "station")
    assert mid["design"][-1] == pytest.approx([3.58, 30])
    assert old["design"] == rows[0]["design"] and end["design"] == rows[-1]["design"]
    assert mid["cut_m2"] == pytest.approx(5.5*.9+.5*.9*.9*1.2)
    source = saved(folder/"history.json")
    assert source.rows[1]["area_m2"]["soil"] == pytest.approx(5.436)
    assert road_mass.reopen(road_mass.from_history(folder, sha256(folder/"history.json")))["sections"][1]["area_m2"]["soil"] == pytest.approx(5.436)
    reset = with_edit(restored, mid, {}, planning={})
    assert "section_edits" not in reset.project and reset.project["templates"] == state.project["templates"]
    assert mode(at, "right") == "manual"


@pytest.mark.parametrize("manual,expected", [(None, "5.4"), (4.25, "4.3"), (0, "0.0")])
def test_cad_soil_cell(road, tmp_path, manual, expected):
    if manual is None:
        state = deepcopy(road.initial)
        state.project["profile"].insert(1, dict(station_m=10, elevation_m=29.1))
        path = road.save(state, tmp_path)[0]/"history.json"
    else:
        original = tmp_path/"원본"
        original.mkdir()
        path = mass(original, [(10, manual)])
    src = saved(path)
    for cfg in (road_plot.Options(), road_plot.Options(first=1, last=1)):
        output, record = src.publish(tmp_path/"출력", {"횡단면도": cfg})
        at = next(p for p in record["drawings"]["횡단면도"]["positions"] if p["station"] == 10)
        m = ezdxf.readfile(output/"횡단면도.dxf").modelspace()
        def read(x, y, *, space=m, right=False):
            # 서식 4의 수치는 오른쪽 기준선 정렬이다. 글꼴에 따라 이동하는 삽입점과 구분한다.
            return [e.dxf.text for e in space.query("TEXT")
                    if (e.dxf.halign == 2) == right
                    and abs(e.get_placement()[1].x-at["center_x"]-x) < 1e-5
                    and abs(e.get_placement()[1].y-at["foot"]-y) < 1e-5]
        assert read(-49, 18) == ["흙깎기"] and read(-37, 27) == ["토 사"]
        legacy = src.draw("횡단면도", cfg, layout=3).space
        for x, y, value in [(-24.2, 27, expected), (12, 33, "5.4" if manual is None else "6.0"),
                            (48, 39, "자동" if manual is None else "수동")]:
            assert read(x, y, space=legacy) == [value]
        assert read(-18.2, 25.5, right=True) == [expected]
        assert read(17.8, 31.5, right=True) == (["5.4"] if manual is None else ["6.0"])
        assert read(53.8, 37.5, right=True) == (["자동"] if manual is None else ["수동"])
        if manual is None:
            assert "공종 자동계산" in read(0, 3)[0]
            assert not any(at["center_x"]-54 < e.dxf.start.x < at["center_x"]+54
                           and e.dxf.start.x == e.dxf.end.x
                           and min(e.dxf.start.y, e.dxf.end.y) < at["foot"]+3 < max(e.dxf.start.y, e.dxf.end.y)
                           for e in m.query('LINE[layer=="표주요선"]'))


def test_manual_width_ui(road, app):
    from kpg.design_edit_dialogs import SectionDialog
    from kpg.design_editor import DesignEditor
    view = DesignEditor()
    view._mount(road)
    view.select(1)
    view.road_bar.show_view(2)
    dialog = SectionDialog(view, ("left", "manual"))
    dialog.modes["right"].setCurrentText("수동")
    assert not dialog.fields["left_width_m"].isEnabled() and not dialog.fields["right_width_m"].isEnabled()
    dialog.modes["right"].setCurrentText("측점기초")
    assert dialog.fields["right_width_m"].isEnabled()
    dialog.fields["right_width_m"].setText("2.5")
    dialog.slopes["right"][0].setChecked(True)
    dialog.apply.click()
    row = road.preview(dialog.updated)["sections"][1]
    assert row["design"][-1] == pytest.approx([3.7, 30])
    assert view.state == road.initial
    view.close()
