"""원곡선의 비대칭 단면·표시 문자와 CAD 재개본의 선분 진단."""
from dataclasses import replace
from math import dist, pi, tan

import ezdxf
import pytest

from kpg import design_start
from kpg.road_check import _plan_lines, check, compare_pair
from kpg.road_plot import Plot, _fit_station_labels, defaults
from kpg.road_plot_dialog import Canvas
from test_design_132 import app
from test_design_139 import saved, src

pytestmark = pytest.mark.unit


def test_asymmetric_curve(tmp_path, app):
    _, terrain = design_start.example(tmp_path)
    ips = [dict(e_m=0, n_m=0), dict(e_m=40, n_m=0, radius_m=10), dict(e_m=40, n_m=40)]
    cfg = dict(name="원곡선", crs="합성", datum="합성", site=False, layer="", interval=10,
               left=3.5, right=3, cross=0, pavement=0, start_z=29, end_z=29, reverse=False,
               terrain=dict(kind="tin", max_edge_m=30, max_slope_deg=70), plan=dict(start_sta_m=0, ips=ips))
    doc = design_start.create(tmp_path, None, design_start.read_surface(terrain), cfg)
    folder, _ = doc.save(doc.initial, tmp_path)
    road = saved(folder / "history.json")
    kind = "계획평면도"
    opts = defaults(kind)
    plot = road.draw(kind, opts)
    old = road.draw(kind, opts, layout=11)
    labels = plot.space.query('TEXT[layer=="측점문자"]')
    previous = old.space.query('TEXT[layer=="측점문자"]')
    assert len(labels) == len(previous) == 10
    for e, ref in zip(labels, previous):
        assert (e.dxf.text, e.get_placement(), e.dxf.height) == (ref.dxf.text, ref.get_placement(), 2)
        assert ref.dxf.width == 1
    assert .55 < labels[2].dxf.width < 1 and labels[5].dxf.width == 1
    assert not plot.issues
    canvas = Canvas()
    canvas.show_plot(plot)
    bounds = {item.text(): item.sceneBoundingRect() for item in canvas.scene().items() if hasattr(item, "text")}
    assert not bounds["0+20.0000"].intersects(bounds["0+30.0000"])
    assert [r["cut_m2"] for r in road.rows] == pytest.approx([6.5]*10)
    target = 60+5*pi
    out, report = road.publish(tmp_path, {kind: opts}, include_table=True)
    assert report["table"]["totals"]["cut_m3"] == pytest.approx(6.5*target)
    assert check(out, road).same
    drawing = ezdxf.readfile(out / "계획평면도.dxf")
    length, duplicates, shared = _plan_lines(drawing)
    assert float(length) == pytest.approx(target, abs=1e-6) and duplicates == 0 and shared > 0
    arcs = []
    for edge in drawing.modelspace().query('LWPOLYLINE[layer=="길어깨선"]'):
        pts = edge.get_points("xy")
        if pts[0][0] >= 30 and pts[-1][1] <= 10:
            assert len(pts) > 2
            radius = 6.5 if pts[-1][0] <= 36.5 else 13
            assert all(dist(p, (30, 10)) == pytest.approx(radius) for p in pts)
            arcs.append(radius)
    assert sorted(arcs) == [6.5, 6.5, 13, 13]


@pytest.mark.parametrize("kind", ["계획평면도", "선형도"])
def test_station_spacing(src, kind):
    opts = defaults(kind)
    plot = src.draw(kind, replace(opts, interval=20))
    assert [p.dxf.width for p in plot.space.query('TEXT[layer=="측점문자"]')] == [1, 1]
    view = Plot(kind)
    for x in (0, 2):
        view.text("측점문자", (x, .5), f"0+{x}.0000", 2)
    _fit_station_labels(view)
    assert "간격 부족" in view.issues[0] and all(e.dxf.width == .55 for e in view.space)


def test_ground_labels_keep_offsets(src):
    kind = "횡단면도"
    row = src.rows[1]
    z = row["ground_z_m"]
    row["entered_ground"] = [(x, z) for x in (-3, -2.26, 0, 3)]
    old = src.draw(kind, defaults(kind), layout=11)
    new = src.draw(kind, defaults(kind))
    assert "지반고 인출문자 겹침 가능" in old.layout_checks[1]["notes"]
    assert not new.layout_checks[1]["notes"]
    assert old.positions == new.positions
    labels = 'TEXT[layer=="인출문자"]'
    moves = []
    for a, b in zip(old.space.query(labels), new.space.query(labels), strict=True):
        assert (a.dxf.text, a.dxf.insert.x, a.dxf.rotation) == (b.dxf.text, b.dxf.insert.x, b.dxf.rotation)
        moves.append(b.dxf.insert.y-a.dxf.insert.y)
    assert [d for d in moves if d] == pytest.approx([6])


def test_shared_geometry_and_blocks(tmp_path):
    a, b = tmp_path/"원본.dxf", tmp_path/"재개.dxf"
    d = ezdxf.new(units=6)
    m = d.modelspace()
    d.layers.add("선형중심선")
    attrs = {"layer": "선형중심선"}
    m.add_lwpolyline([(0, 0, 0), (10, 0, tan(pi/8)), (20, 10, 0)], format="xyb", dxfattribs=attrs)
    m.add_arc((10, 10), 10, 270, 360, dxfattribs=attrs)
    m.add_line((10, 0), (0, 0))
    m.add_line((10, 0), (20, 10))  # 원호의 현
    m.add_arc((20, 0), 10, 90, 180)  # 같은 양 끝, 다른 원호
    m.add_line((10, 0, 3), (0, 0, 3))
    d.saveas(a)
    d.blocks.new("기호").add_line((0, 0), (10, 0))
    m.add_blockref("기호", (0, 0))
    d.units = 4
    d.saveas(b)
    before = a.read_bytes(), b.read_bytes()
    message = compare_pair(a, b)
    assert "m → mm (확인 필요)" in message and "41.415927 → 41.415927" in message
    assert "같은 도면층 중복 1 → 1" in message and "다른 도면층 공통 1 → 1" in message
    assert "전체 객체 대조 보류" in message and "INSERT" in message
    assert before == (a.read_bytes(), b.read_bytes())
