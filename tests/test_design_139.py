"""도로 주창·공종판에서 출력한 원본 DXF를 다시 읽어 선과 표를 별도로 검산한다."""
from copy import deepcopy
from dataclasses import replace
import json

import ezdxf
import pytest

from kpg import road_plot as plot
from kpg.design_section import with_edit
from kpg.ground_levels import change_sides
from kpg.report import sha256
from kpg.road_sheets import road_input
from test_design_132 import app, road as mass
from test_design_134 import road

pytestmark = pytest.mark.unit


def saved(file):
    return plot.Source(file, sha256(file), road_input(file)[3])


@pytest.fixture
def src(tmp_path):
    original = tmp_path/"설계 원본"
    original.mkdir()
    return saved(mass(original, [(10, 4.25)]))


def coords(doc, name):
    return [list(p.get_points("xy")) for p in doc.modelspace().query(f'LWPOLYLINE[layer=="{name}"]')]


def test_mass_drawing_roundtrip(src, tmp_path):
    out, record = src.publish(tmp_path/"사본", {k: plot.defaults(k) for k in plot.KINDS})
    assert json.loads((out/"cad.json").read_bytes()) == record
    dxfs = [ezdxf.readfile(out/(k+".dxf")) for k in plot.KINDS]
    assert [d.units for d in dxfs] == [4, 4, 6, 6]
    cross, profile, line, plan = dxfs
    assert cross.layers.get("지반선").color == 1 and cross.layers.get("횡단계획선").color == 4
    ground, design = coords(cross, "지반선"), coords(cross, "횡단계획선")
    assert len(ground) == len(design) == 3
    assert ground[1][0] == (370.5, 322) and ground[1][-1] == (430.5, 322)
    assert design[1][0] == (370.5, 312) and design[1][-1] == (430.5, 312)
    assert ground[0][0][1] < 322 < ground[2][0][1]
    texts = {e.dxf.text for e in cross.modelspace().query('TEXT[layer=="표내용문자"]')}
    assert {"0+10.0000","4.25","4.3","6.0","51.5"} <= texts
    points, = coords(profile, "종단지반선")
    assert points[1] == pytest.approx((85+10/1.2, 205))
    assert coords(profile, "종단계획선")[0][0] == (85, 195)
    assert coords(plan, "선형중심선") == coords(line, "선형중심선")
    axis = coords(plan, "선형중심선")[0]
    for e in plan.modelspace().query('TEXT[layer=="IP문자"]'):
        a, b = axis[:2] if e.dxf.text == "BP" else axis[-1:-3:-1]
        assert sum((e.dxf.insert[j]-a[j])*(b[j]-a[j]) for j in (0, 1)) < 0
    assert not coords(line, "절성토경계") and coords(plan, "절성토경계")
    for p in out.glob("*.dxf"):
        assert record["drawings"][p.stem]["sha256"] == sha256(p)


@pytest.mark.parametrize("form", plot.FORMS)
def test_one_section(src, form):
    p = src.draw("횡단면도", plot.Options(first=1, last=1, form=form))
    assert [s["station"] for s in p.positions] == [10]
    assert bool(coords(p.doc, "지반선")) == (form != "토적표만")
    assert bool(p.space.query('TEXT[layer=="표내용문자"]')) == (form != "토적표없이")


def test_options_and_integrity(src, tmp_path):
    for delta in (dict(first=2,last=0), dict(vertical=0), dict(per_column=7),
                  dict(horizontal=1), dict(columns=20), dict(interval=float("inf"))):
        with pytest.raises(ValueError):
            src.draw("횡단면도", plot.Options(**delta))
    p = src.draw("횡단면도", plot.Options(ground_only=True, interval=20, grid=True))
    assert not coords(p.doc, "횡단계획선") and p.space.query('LINE[layer=="보조그리드선"]')
    assert [s["station"] for s in p.positions] == [0,20]
    src.path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        src.publish(tmp_path/"새 폴더", {"횡단면도": plot.Options()})
    assert not list((tmp_path/"새 폴더").glob("road-cad-*"))


def test_new_station_and_redraw(road, tmp_path):
    state = deepcopy(road.initial)
    state.project["additional_stations_m"] = [13]
    out, _ = road.save(state, tmp_path)
    a = saved(out/"history.json")
    kinds = {k: plot.defaults(k) for k in plot.KINDS}
    folder, old = a.publish(tmp_path, kinds)
    for item in old["drawings"].values():
        assert [r["station"] for r in item["positions"]] == [0,10,13,20]
    state = change_sides(state, a.rows[1], dict(left=[[3,30],[6,30]], right=[[3,30.2],[6,30]]))
    edit = with_edit(state, a.rows[1], {"right_width_m": 2.5})
    other, _ = road.save(edit, tmp_path)
    changed = saved(other/"history.json")
    second, new = changed.publish(tmp_path, kinds)
    assert folder != second
    for k in kinds:
        assert old["drawings"][k]["sha256"] == sha256(folder/(k+".dxf"))
    first = ezdxf.readfile(folder/"횡단면도.dxf")
    result = ezdxf.readfile(second/"횡단면도.dxf")
    before, after = [coords(d, "횡단계획선") for d in (first,result)]
    assert before[1][-1][0]-after[1][-1][0] == pytest.approx(5)
    assert before[:1]+before[2:] == after[:1]+after[2:]
    assert coords(result,"지반선")[1][-1][0]-coords(result,"지반선")[1][0][0] == 120


def test_basic_and_shortcuts(app, src, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from kpg.road_plot_dialog import Basic, Drawing
    form = Basic(None, src, "횡단면도", 1, plot.Options())
    assert form.inputs["horizontal"].value() == form.inputs["vertical"].value() == 100
    form.inputs["first"].setCurrentIndex(1)
    form.inputs["last"].setCurrentIndex(0)
    form.accept()
    assert form.error.text()
    form.inputs["last"].setCurrentIndex(1)
    form.accept()
    assert form.cfg == replace(plot.Options(), first=1, last=1)
    view = Drawing(None, src, tmp_path/"도면", "횡단면도", 1, form.cfg)
    view.show()
    view.activateWindow()
    app.processEvents()
    assert view.stations.currentData() == 1
    view.locate()
    from PySide6.QtCore import QTimer
    from kpg.road_publication_dialog import OutputName, OutputForm
    steps = []
    def confirm():
        dialog = app.activeModalWidget()
        steps.append(type(dialog))
        if isinstance(dialog, OutputName):
            QTimer.singleShot(0, confirm)
        dialog.accept()
    QTimer.singleShot(0, confirm)
    QTest.keyClick(view, Qt.Key_D, Qt.AltModifier)
    assert steps == [OutputName, OutputForm]
    app.processEvents()
    assert view.folder and (view.folder/"횡단면도.dxf").is_file()
    view.close()
    view.deleteLater()
    form.deleteLater()
