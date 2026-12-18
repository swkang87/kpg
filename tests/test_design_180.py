"""계획평면 원곡선의 주석 및 제원표가 출력과 재검사에서 유지되는지 확인한다."""
from dataclasses import replace
from math import pi, sqrt

import ezdxf
import pytest
from ezdxf.enums import TextEntityAlignment as Align

from designcore.alignment import build_alignment, build_road_alignment
from kpg import design_start
from kpg.road_check import _objects, check
from kpg.road_plan_ip import _angle, draw_ips
from kpg.road_plot import Plot, defaults
from kpg.road_plot_dialog import Basic, Canvas
from test_design_132 import app
from test_design_139 import saved, src

pytestmark = pytest.mark.unit
KIND = "계획평면도"


def curve(turn=1, start=0, spiral=False):
    ip = dict(e_m=40, n_m=0, radius_m=10)
    if spiral:
        ip["spiral_a_m"] = 4
    return build_road_alignment([dict(e_m=0, n_m=0), ip, dict(e_m=40, n_m=40*turn)], start)


def draw(line, start=None, end=None):
    p = Plot(KIND, 13)
    p.doc.linetypes.add("CONTIN", pattern=[0.])
    draw_ips(p, line, line.start_sta_m if start is None else start, line.end_sta_m if end is None else end, True)
    return p


def table_values(ref):
    labels = [e.dxf.text for e in ref.block().query("TEXT")]
    return dict(zip(labels[::2], labels[1::2], strict=True))


@pytest.mark.parametrize("turn", [1, -1])
def test_ip_coordinates_and_leaders(turn):
    line = curve(turn, 980)
    p = draw(line)
    dots = p.space.query('INSERT[layer=="IP심볼"]')
    assert [tuple(e.dxf.insert) for e in dots] == [(0, 0, 0), (40, 0, 0), (40, turn*40, 0)]
    assert [e.dxf.radius for e in dots[1].block().query("CIRCLE")] == [.7, 1]
    bp, ip, ep = p.space.query('INSERT[layer=="곡선정보심볼"]')
    assert table_values(bp)["I P"] == "BP" and table_values(ep)["I P"] == "EP"
    assert table_values(ip) == {"I P": "1", "X": "0.00000", "Y": "40.00000", "I A": "90-0-0.00",
                                "R": "10.00000", "T L": "10.00000", "C L": "15.70796", "S L": "4.14214"}
    assert ip.dxf.rotation == (turn*45) % 360
    if turn == 1:
        assert tuple(ip.dxf.insert) == pytest.approx((40-6.5/sqrt(2), -38.5/sqrt(2), 0))
    bc, ec = p.space.query('LINE[layer=="곡선제원인출선"]')
    assert tuple(bc.dxf.start) == pytest.approx((30, 0, 0))
    assert tuple(ec.dxf.start) == pytest.approx((40, turn*10, 0))
    leaders = p.space.query('TEXT[layer=="곡선제원문자"]')
    assert 10 < turn*leaders[0].dxf.insert.y < turn*bc.dxf.end.y
    assert ec.dxf.end.x < leaders[2].dxf.insert.x < 30
    labels = [e.dxf.text for e in leaders]
    assert labels == ["BC", "STA 1+10.0000", "EC", "STA 1+25.7080"]
    assert {"IP1", "R = 10.0"} <= {e.dxf.text for e in p.space.query("TEXT")}


def test_partial_and_spiral_do_not_invent_ips():
    assert _angle(9+59/60+59.999/3600) == "10-0-0.00"
    for p in (draw(curve(), 35), draw(curve(spiral=True))):
        assert p.issues and not p.space.query('LINE[layer=="IP라인"]')
        assert not p.space.query('TEXT[layer=="곡선제원문자"]')
        assert "IP1" not in {e.dxf.text for e in p.space.query("TEXT")}
    assert [e.dxf.text for e in draw(curve(), 35).space.query("TEXT")] == ["EP"]
    assert not draw(curve(), 5, 20).space.query("INSERT LINE")


def test_grid_labels_move_along_their_own_axis():
    line = curve()
    p = Plot(KIND, 13)
    p.doc.linetypes.add("CONTIN", pattern=[0.])
    p.text("도각좌표문자", (12, 12), "10", 3, 270, align=Align.RIGHT)
    p.text("도각좌표문자", (8, 12), "10", 3, align=Align.RIGHT)
    p.text("도각좌표문자", (108, 112), "110", 3, align=Align.RIGHT)
    draw_ips(p, line, 0, line.end_sta_m, True, 100)
    vertical, horizontal, far = p.space.query('TEXT[layer=="도각좌표문자"]')
    x, y, _ = vertical.get_placement()[1]
    assert x == 12 and 12 < y < 62
    x, y, _ = horizontal.get_placement()[1]
    assert -42 < x < 8 and y == 12
    assert tuple(far.get_placement()[1]) == (108, 112, 0)


def test_two_curves_and_angled_table():
    line = build_alignment([dict(e_m=0, n_m=0), dict(e_m=50, n_m=0, radius_m=20),
                            dict(e_m=100, n_m=50, radius_m=30), dict(e_m=150, n_m=50)])
    p = draw(line)
    assert len(p.space.query('LINE[layer=="IP라인"]')) == 3
    _, a, b, _ = p.space.query('INSERT[layer=="곡선정보심볼"]')
    assert table_values(a)["I A"] == "45-0-0.00"
    assert table_values(b)["C L"] == f"{30*pi/4:.5f}"
    assert table_values(b)["X"] == "50.00000"
    assert len(p.space.query('LINE[layer=="곡선제원인출선"]')) == 4


def test_box_switch_legacy_and_short_straight(src, app, tmp_path):
    cfg = defaults(KIND)
    assert not src.draw(KIND, cfg, layout=12).space.query("INSERT")
    assert not src.draw("선형도", cfg).space.query("INSERT")
    a, b = src.draw(KIND, cfg).space.query('INSERT[layer=="곡선정보심볼"]')
    assert abs(a.dxf.insert.y-b.dxf.insert.y) > 15
    dlg = Basic(None, src, KIND, 0, cfg)
    dlg.inputs["ip_boxes"].button(0).click()
    dlg.accept()
    assert not dlg.cfg.ip_boxes
    plot = src.draw(KIND, dlg.cfg)
    assert not plot.space.query('INSERT[layer=="곡선정보심볼"]')
    assert len(plot.space.query('INSERT[layer=="IP심볼"]')) == 2
    assert check(src.publish(tmp_path, {KIND: dlg.cfg})[0], src).same
    with pytest.raises(ValueError, match="IP 박스"):
        src.draw(KIND, replace(cfg, ip_boxes=1))


def test_saved_circle_preview_and_block_integrity(tmp_path, app):
    _, terrain = design_start.example(tmp_path)
    ips = [dict(e_m=0, n_m=0), dict(e_m=40, n_m=0, radius_m=10), dict(e_m=40, n_m=40)]
    cfg = dict(name="원곡선", crs="합성", datum="합성", site=False, layer="", interval=10,
               left=3.5, right=3, cross=0, pavement=0, start_z=29, end_z=29, reverse=False,
               terrain=dict(kind="tin", max_edge_m=30, max_slope_deg=70), plan=dict(start_sta_m=0, ips=ips))
    doc = design_start.create(tmp_path, None, design_start.read_surface(terrain), cfg)
    folder, _ = doc.save(doc.initial, tmp_path)
    road = saved(folder / "history.json")
    opts = defaults(KIND)
    p = road.draw(KIND, opts)
    assert p.positions == road.draw(KIND, opts, layout=12).positions
    canvas = Canvas()
    canvas.show_plot(p)
    labels = {item.text() for item in canvas.scene().items() if hasattr(item, "text")}
    assert {"IP1", "R = 10.0", "15.70796", "STA 0+45.7080"} <= labels
    out, info = road.publish(tmp_path, {KIND: opts}, include_table=True)
    assert info["drawings"][KIND]["layout"] == 13
    assert info["table"]["totals"]["cut_m3"] == pytest.approx(6.5*(60+5*pi))
    assert check(out, road).same
    cad = ezdxf.readfile(out / "계획평면도.dxf")
    assert _objects(cad) == _objects(p.doc)
    ref = cad.modelspace().query('INSERT[layer=="곡선정보심볼"]')[1]
    ref.block().query("TEXT")[1].dxf.text = "99"
    assert _objects(cad) != _objects(p.doc)
