"""합성 횡단의 포장, L형 측구와 사면 끝을 단면·평면 두 도면에서 검산한다."""
from copy import deepcopy
from dataclasses import replace

import pytest

from designcore.road import build_profile
from designcore.road_detail import read_detail
from kpg import design_start
from kpg.design_section import with_edit
from kpg.road_check import check
from kpg.road_plot import defaults
from kpg.station_info import station_values
from test_design_132 import app
from test_design_139 import saved

pytestmark = pytest.mark.unit


@pytest.fixture
def doc(tmp_path):
    _, terrain = design_start.example(tmp_path)
    cfg = dict(name="상세 횡단", crs="합성", datum="합성", site=False, layer="", interval=10,
               left=8, right=9, cross=0, pavement=0, start_z=29, end_z=29, reverse=False,
               terrain=dict(kind="tin", max_edge_m=30, max_slope_deg=70),
               plan=dict(start_sta_m=0, ips=[dict(e_m=5, n_m=20), dict(e_m=25, n_m=20)]))
    return design_start.create(tmp_path, None, design_start.read_surface(terrain), cfg)


def detailed(doc):
    state = deepcopy(doc.initial)
    data = state.project
    data["cross_detail"] = dict(median_half_m=.5, shoulder_m=2, rounding_m=1,
                                rates=[[0, 6, -6, -1, -6], [20, -6, 6, -6, -1]])
    base = data["templates"][data["template"]]
    base.update(pavement_m=.8, edges={s: dict(slope=dict(cut_hv=1.2, fill_hv=1.5, max_width_m=5))
                                      for s in ("left", "right")})
    return state


def test_cross_geometry_and_earth_line(doc):
    state = detailed(doc)
    a, b, c = doc.preview(state)["sections"]
    assert a["surface"] == [[-8, 29.31], [-6, 29.33], [-.5, 29], [0, 29],
                            [.5, 29], [7, 28.61], [9, 28.49]]
    assert len(a["cross_detail"]["gutters"]) == 20
    assert a["cross_detail"]["gutters"][0][1] == pytest.approx([-8.5, 29.26])
    # 8 m + 측구·배면 + 높이차 * 수평/수직 + 라운딩
    left = 8 + 1.79 + (30-29.31-.29)*1.2 + 1
    right = 9 + 1.79 + (30-28.49-.29)*1.2 + 1
    assert a["design"][0] == pytest.approx([-left, 30])
    assert a["design"][-1] == pytest.approx([right, 30])
    assert a["stripped"][0] == a["design"][0]
    assert dict(a["design"])[0] == pytest.approx(28.2)
    assert b["cross_detail"]["rates"] == [0, 0, -3.5, -3.5]
    assert c["cross_detail"]["rates"] == [-6, 6, -6, -1]
    assert doc.baseline["sections"][0]["surface"] == [[-8, 29], [0, 29], [9, 29]]
    profile = build_profile(state.project["profile"])
    assert station_values(state.project, profile, a)[10:14] == ("6.000000", "-6.000000", "-1.000000", "-6.000000")
    new = doc.preview(with_edit(state, b, {"left_slope_pct": 3}))["sections"]
    assert new[1]["cross_detail"]["rates"][0] == 3
    assert new[1]["cut_m2"] != b["cut_m2"]
    assert [r["design"] for r in new[::2]] == [a["design"], c["design"]]


def test_publish_and_reopen(doc, tmp_path):
    state = detailed(doc)
    path, _ = doc.save(state, tmp_path)
    road = saved(path/"history.json")
    assert "공종별" in road.item_issue
    cfg = {k: defaults(k) for k in ("횡단면도", "계획평면도")}
    plan = road.draw("계획평면도", cfg["계획평면도"]).space
    edges = list(plan.query('LWPOLYLINE[layer=="절성토경계"]'))
    assert len(edges) == 2 and len(edges[0]) == 21
    for i, row in enumerate(road.rows):
        for edge, j in zip(edges, (0, -1)):
            assert edge[10*i][:2] == pytest.approx((5+i*10, 20-row["design"][j][0]))
    assert len(plan.query('LINE[layer=="절토사면"]')) == 22
    coarse = road.draw("계획평면도", replace(cfg["계획평면도"], plan_step=5)).space
    assert len(coarse.query('LINE[layer=="절토사면"]')) == 22
    assert len(coarse.query('LWPOLYLINE[layer=="길어깨선"]')[0]) == 5
    cross = road.draw("횡단면도", cfg["횡단면도"]).space
    assert len(cross.query('LINE[layer=="측구구조물"]')) == 60
    assert len(cross.query('LINE[layer=="횡단계획선"]')) == 48
    assert len(cross.query('LWPOLYLINE[layer=="땅깎기선"]')) == 6
    blank = road.draw("횡단면도", replace(cfg["횡단면도"], ground_only=True)).space
    assert not blank.query('LINE[layer=="측구구조물"]')
    part = road.draw("계획평면도", replace(cfg["계획평면도"], first=1, shoulders=False)).space
    assert not part.query('LWPOLYLINE[layer=="길어깨선"]')
    assert len(part.query('LWPOLYLINE[layer=="절성토경계"]')[0]) == 11
    folder, _ = road.publish(tmp_path/"검사", cfg)
    assert check(folder, road).same


def test_incomplete_does_not_produce_quantities(doc):
    state = detailed(doc)
    detail = state.project["cross_detail"]
    detail["rounding_m"] = 7
    with pytest.raises(ValueError, match="지반"):
        doc.preview(state)
    detail["rounding_m"] = 0
    assert doc.preview(state)["quantity_complete"]
    detail["rates"][1][0] = 19
    with pytest.raises(ValueError, match="범위"):
        doc.preview(state)
    detail["rates"][1][0] = 0
    with pytest.raises(ValueError, match="중복"):
        read_detail(detail)
    detail["rates"][1][0] = 20
    detail["shoulder_m"] = 8
    with pytest.raises(ValueError, match="차로"):
        doc.preview(state)


def test_dialog_and_recovery(doc, app, tmp_path, monkeypatch):
    from kpg.design_editor import DesignEditor
    from kpg.road_detail_dialog import DetailDialog
    monkeypatch.setattr("kpg.design_backup.location", lambda: tmp_path/"복구")
    view = DesignEditor()
    view._mount(doc)
    d = DetailDialog(view)
    d.table.item(0, 1).setText("6")
    d.table.item(0, 2).setText("-6")
    d.shoulders()
    d.inputs["pavement_m"].setText("nan")
    d.accept()
    assert d.updated is None and d.error.text()
    d.inputs["pavement_m"].setText(".8")
    d.accept()
    assert d.updated.project["cross_detail"]["rates"][0] == [0, 6, -6, -1, -6]
    assert "cross_detail" not in view.state.project
    assert doc.preview(d.updated)["quantity_complete"]
    from kpg.design_backup import Backups
    backups = Backups(doc)
    saved_state = detailed(doc)
    controls = saved_state.project["cross_detail"]["rates"]
    controls.insert(1, [7, 1.12345678912345, -2, -4, -4])
    restored, record = backups.restore(backups.store(saved_state))
    assert restored == saved_state
    from PySide6.QtTest import QTest

    def settle():
        for _ in range(2000):
            if not view.timer.isActive() and not view.job and not view.pending:
                break
            QTest.qWait(10)
        assert view.record, view.notice.text()

    view._change(restored)
    settle()
    assert view.record["sections"] == record["sections"]
    view.select(1)
    grade = view.form.stack.currentWidget().fields["left"]["slope_pct"]
    assert grade.isReadOnly()
    assert float(grade.text()) == pytest.approx(record["sections"][1]["cross_detail"]["rates"][0], abs=1e-6)
    assert view.form.values()[0]["templates"]["기본"]["left"]["slope_pct"] == 0
    again = DetailDialog(view)
    assert again.stations == [0, 7, 10, 20]
    assert again.values().project["cross_detail"]["rates"] == controls
    again.table.item(2, 2).setText("2")
    assert again.values().project["cross_detail"]["rates"][2][2] == 2
    again.active.setChecked(False)
    assert "cross_detail" not in again.values().project
    again.close()
    d.close()
    view.undo()
    settle()
    view.close()
