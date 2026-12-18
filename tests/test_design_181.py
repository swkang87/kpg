"""복합 선형의 접점과 주석 이동을 설계 좌표·수량과 독립적으로 검증한다."""
from dataclasses import replace
from math import hypot

import ezdxf
import pytest
from shapely import LineString, Polygon

from kpg import design_start
from kpg.design_plan_dialog import PlanDialog
from kpg.road_check import _objects, check
from kpg.road_plot import defaults
from kpg.road_plot_dialog import Basic, Drawing
from test_design_132 import app
from test_design_139 import coords, saved, src
from test_design_180 import table_values

pytestmark = pytest.mark.unit
KIND = "계획평면도"
IPS = [dict(e_m=2, n_m=3), dict(e_m=2, n_m=21, radius_m=18, spiral_a_m=9),
       dict(e_m=37, n_m=39, radius_m=16), dict(e_m=37, n_m=57)]


@pytest.fixture
def mixed(tmp_path):
    _, terrain = design_start.example(tmp_path)
    cfg = dict(name="복합 선형", crs="합성", datum="합성", site=False, layer="", interval=20,
               left=3, right=3, cross=0, pavement=0, start_z=29, end_z=29, reverse=False,
               terrain=dict(kind="tin", max_edge_m=30, max_slope_deg=70), plan=dict(start_sta_m=0, ips=IPS))
    doc = design_start.create(tmp_path, None, design_start.read_surface(terrain), cfg)
    doc.initial.project["additional_stations_m"] = [13]
    folder, _ = doc.save(doc.initial, tmp_path)
    return saved(folder / "history.json")


def test_paste_and_reverse(app, monkeypatch):
    d = PlanDialog(None, dict(ips=IPS), 20)
    table = d.ips.table
    assert table.item(1, 4).text() == "9" and "TS 4.739" in d.info.text()
    table.item(1, 4).setText("8")
    assert not d.apply.isEnabled() and "대칭" in d.info.text()
    table.setCurrentCell(1, 1)
    monkeypatch.setattr(type(app.clipboard()), "text", lambda _: "21\t2\t18\t9\t9\n39\t37\t16\t0\t0")
    d.ips._paste()
    assert d.plan["ips"] == IPS
    d.reverse.click()
    assert d.plan["ips"] == IPS[::-1]
    d.reject()
    d.deleteLater()


def test_spiral_reopen_and_contacts(mixed, tmp_path):
    c, arc = mixed.line.curves
    assert mixed.line.end_sta_m == pytest.approx(71.064958857)
    assert c.bc_m-c.ts_m == pytest.approx(4.5)
    assert c.st_m-c.ec_m == pytest.approx(4.5)
    p = mixed.draw(KIND, defaults(KIND))
    assert p.layout == 14
    assert len(p.positions) == 12
    assert [e.dxf.name for e in p.space.query('INSERT[layer=="주보조측점심볼"]')].count("1-추가측점") == 1
    tables = p.space.query('INSERT[layer=="곡선정보심볼"]')
    assert len(tables) == 4
    first, second = map(table_values, tables[1:3])
    assert first["X"] == "21.00000" and first["Y"] == "2.00000" and first["A"] == "9.00000"
    assert first["TCL"] == "24.22414" and first["C L"] == "15.22414" and "A" not in second
    mid = mixed.line.at((c.bc_m+c.ec_m)/2)
    assert float(first["S L"]) == pytest.approx(hypot(mid.e_m-2, mid.n_m-21), abs=5e-6)
    leaders = p.space.query('LINE[layer=="곡선제원인출선"]')
    for e, s in zip(leaders, (c.ts_m, c.bc_m, c.ec_m, c.st_m, arc.bc_m, arc.ec_m), strict=True):
        pos = mixed.line.at(s)
        assert tuple(e.dxf.start) == pytest.approx((pos.e_m, pos.n_m, 0))
        ray = LineString([tuple(e.dxf.start)[:2], tuple(e.dxf.end)[:2]])
        for b in tables:
            border = Polygon([tuple(b.matrix44().transform((x, y, 0)))[:2]
                              for x, y in ((0, 0), (45, 0), (45, -5*len(table_values(b))), (0, -5*len(table_values(b))))])
            assert not ray.intersects(border)
    old = mixed.draw(KIND, defaults(KIND), layout=13)
    assert any("IP1" in issue for issue in old.issues)
    out, _ = mixed.publish(tmp_path, {KIND:defaults(KIND)}, include_table=True)
    assert check(out, mixed).same


def test_cut_inside_both_curves(mixed, tmp_path):
    opts = replace(defaults(KIND), first=4, last=9, chain=5, grid_step=0)
    p = mixed.draw(KIND, opts)
    assert [pos["station"] for pos in p.positions][::5] == [20, 60]
    assert not p.space.query('INSERT[layer=="IP심볼"]')
    assert not p.space.query('LINE[layer=="IP라인"]')
    assert [e.dxf.text for e in p.space.query('TEXT[layer=="곡선제원문자"]')][::2] == ["CS", "ST", "BC"]
    for e, s in zip(p.space.query('INSERT[name=="1-보조측점"]'), range(20, 60, 5), strict=True):
        pos = mixed.line.at(s)
        assert tuple(e.dxf.insert) == pytest.approx((pos.e_m, pos.n_m, 0))
    out, _ = mixed.publish(tmp_path, {KIND:opts})
    assert check(out, mixed).same
    with pytest.raises(ValueError, match="서로 다른"):
        mixed.draw(KIND, replace(opts, first=9))


def test_notes_are_only_for_drawing(mixed, tmp_path):
    base = mixed.draw(KIND, defaults(KIND))
    key = next(k for k in base.annotations.values() if k.startswith("leader:TS:"))
    cfg = replace(defaults(KIND), plan_moves={"box:1":[-5, 8], key:[2, -2], "radius:2":[5, 2]})
    moved = mixed.draw(KIND, cfg)
    assert coords(base.doc, "선형중심선") == coords(moved.doc, "선형중심선")
    assert base.positions == moved.positions
    for a, b in zip(base.space, moved.space, strict=True):
        move = cfg.plan_moves.get(base.annotations.get(a))
        if move:
            if a.dxftype() == "LINE":
                assert a.dxf.start == b.dxf.start
                diff = b.dxf.end-a.dxf.end
            else:
                diff = b.dxf.insert-a.dxf.insert
            assert tuple(diff) == pytest.approx((*move, 0))
    out, _ = mixed.publish(tmp_path, {KIND:cfg}, include_table=True)
    assert check(out, mixed).same
    cad = ezdxf.readfile(out / "계획평면도.dxf")
    assert _objects(cad) == _objects(moved.doc)
    cad.blocks.get("1-주측점").query("CIRCLE")[0].dxf.radius = .8
    assert _objects(cad) != _objects(moved.doc)


def test_plan_undo_and_range(app, src, tmp_path):
    w = Drawing(None, src, tmp_path, KIND, 1, defaults(KIND), start_plan=True)
    w.init_plan.trigger()
    initial = w.cfg
    assert w.cad_mode.isVisible()
    w.cad_mode.trigger()
    w.move_note("box:0", 7, 8)
    assert w.cfg.plan_moves == {"box:0":[7, 8]}
    w.undo_layout.trigger()
    assert w.cfg == initial and w.stations.currentData() == 1
    w.redo_layout.trigger()
    assert w.cfg.plan_moves == {"box:0":[7, 8]}
    w.reject()
    assert not w.canvas.edit_notes
    d = Basic(w, src, KIND, 1, w.cfg)
    d.inputs["first"].setCurrentIndex(2)
    d.accept()
    assert d.error.text()
    d.inputs["first"].setCurrentIndex(1)
    d.accept()
    w.refresh(d.cfg)
    assert len(w.plot.positions) == 2
    w.init_plan.trigger()
    assert w.cfg == initial
    w.deleteLater()


@pytest.mark.parametrize("bad", [{"box:0":[0, float("nan")]}, {"box:0":[True, 2]}, ["box:0"]])
def test_bad_delta(src, bad):
    with pytest.raises(ValueError, match="이동"):
        src.draw(KIND, replace(defaults(KIND), plan_moves=bad))
