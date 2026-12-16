"""직원 시범용 평면선형 입력과 저장판 연결을 합성 지형에서 검사한다."""
from copy import deepcopy
from math import pi

import pytest

from kpg import design_start as start, road_mass
from kpg.design_history import open_folder
from kpg.report import sha256

pytestmark = pytest.mark.unit


@pytest.fixture
def app():
    widgets = pytest.importorskip("PySide6.QtWidgets")
    pytest.importorskip("qtawesome")
    return widgets.QApplication.instance() or widgets.QApplication([])


@pytest.fixture
def plan():
    return dict(start_sta_m=0, station_interval_m=10,
                ips=[dict(e_m=0, n_m=0), dict(e_m=40, n_m=0, radius_m=10), dict(e_m=40, n_m=40)])


def test_plan_table(app, plan):
    from kpg.design_plan_dialog import PlanDialog
    d = PlanDialog(None, plan, 10)
    table = d.ips.table
    assert table.horizontalHeader().logicalIndex(0) == 1
    assert [table.verticalHeaderItem(i).text() for i in range(3)] == ["BP", "IP1", "EP"]
    assert "BC 30.000" in d.info.text() and "EC 45.708" in d.info.text()
    table.setCurrentCell(2, 1)
    d.ips.remove()
    assert table.rowCount() == 3
    d.ips.add()
    assert table.currentRow() == 2 and table.verticalHeaderItem(3).text() == "EP"
    d.ips.remove()
    table.item(1, 2).setText("100")
    assert not d.apply.isEnabled()
    table.item(1, 2).setText("10")
    d.reverse.click()
    assert d.plan["ips"] == plan["ips"][::-1]
    d.reject()
    assert plan["ips"][0]["e_m"] == 0
    d.deleteLater()


def test_direct_road(app, tmp_path, plan):
    from kpg.design_forms import RoadForms
    _, terrain = start.example(tmp_path)
    plan["start_sta_m"] = 100
    cfg = dict(name="연습 도로", crs="합성", datum="합성", site=False, layer="", interval=10,
               left=3, right=3, cross=0, pavement=0, start_z=29, end_z=29, reverse=False,
               terrain=dict(kind="tin", max_edge_m=30, max_slope_deg=70), plan=plan)
    doc = start.create(tmp_path, None, start.read_surface(terrain), cfg)
    assert doc.baseline["cut_m3"] == pytest.approx(6*(60+5*pi))
    assert len(doc.baseline["sections"]) == 10
    form = RoadForms()
    state = deepcopy(doc.initial)
    form.set_data(state.project, state.alignment)
    form.ips.table.item(1, 2).setText("15")
    state.project, state.alignment = form.values()
    length = 50+7.5*pi
    assert state.project["profile"][-1]["station_m"] == pytest.approx(100+length)
    folder, _ = doc.save(state, tmp_path)
    assert open_folder(folder)[2]["cut_m3"] == pytest.approx(6*length)
    mass = road_mass.from_history(folder, sha256(folder/"history.json"))
    assert road_mass.reopen(mass)["summaries"][0]["cut_m3"] == pytest.approx(6*length)
    form.deleteLater()


def test_plan_before_background(app, tmp_path, plan):
    from kpg.design_start_dialog import StartDialog
    from kpg.plan_base import BaseMap
    view = StartDialog()
    view.mode.setCurrentIndex(1)
    view.use_plan(plan)
    assert view.direct_plan() and view.canvas.plan_path[0] == (0, 0)
    assert not view.canvas.grab().isNull()
    view.reverse.setChecked(True)
    view.interval.setText("5")
    drawing, _ = start.example(tmp_path)
    view.action = "map"
    from types import SimpleNamespace
    view.job = SimpleNamespace(result=BaseMap(drawing), error=None, deleteLater=lambda: None)
    view.finished_job()
    assert view.direct_plan() and view.canvas.plan_path[0] == (40, 40)
    assert view.interval.text() == "5" and view.reverse.isChecked()
    view.deleteLater()
