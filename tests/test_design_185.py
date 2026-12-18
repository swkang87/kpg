"""반경이 다른 반향곡선과 절성토 전환부의 상세 계획평면도."""
from dataclasses import replace
from math import dist

import pytest

from designcore.alignment import build_road_alignment
from designcore.superelevation import automatic
from kpg import design_start, road_detail_plot, road_gutter
from kpg.road_check import check
from kpg.road_plot import defaults
from test_design_139 import saved
from test_design_132 import app
from test_design_182 import detailed, doc
from test_design_183 import axis

pytestmark = pytest.mark.unit


def alignment(radius=25):
    ips = axis()
    ips[1]["radius_m"] = radius
    return ips


def test_different_rates():
    line = build_road_alignment(alignment())
    stations = [0, 13.1935, 20, 40, 46.131, 60, line.end_sta_m]
    plan = automatic(line, stations, width=7.75)
    assert plan.peaks == (5, 6)
    assert plan.pivot == 46.131
    assert plan.transition == pytest.approx((13.1935, 85.656))
    assert [v[1] for v in plan.rows] == pytest.approx(
        [4.339006, 5, 3.966755, .930702, 0, -2.105352, -3.65776], abs=.00001)
    assert plan.rows[4][1:] == [0, 0, -4, -4]
    assert automatic(line, stations, width=7.75, pivot=47).pivot == 47
    reverse = build_road_alignment([dict(ip, e_m=-ip["e_m"]) for ip in alignment()], 10)
    reflected = automatic(reverse, [s+10 for s in stations], width=7.75)
    assert reflected.pivot == 56.131
    for row, (_, a, b, c, d) in zip(reflected.rows, plan.rows, strict=True):
        assert row[1:] == pytest.approx([b, a, d, c])
    for radius in (24.999, 25.001, 26):
        other = automatic(build_road_alignment(alignment(radius)), [20], width=7.75)
        assert other.peaks == ((6, 6) if radius < 25 else (5, 6))
        start, end = other.transition
        assert (other.pivot-start)/(end-other.pivot) == pytest.approx(other.peaks[0]/other.peaks[1])


def test_chords():
    path = [0j, 1+0j, 2+.3j, 3+0j, 4+0j, 5+0j]
    assert road_gutter._refine(path, [0, 1, 3, 5]) == [0, 1, 2, 3, 5]
    assert not road_gutter._within([0j, 2+0j, 1+0j], 0, 2, .125)


def mixed(tmp_path, grade, radius=25, auto=False):
    path = tmp_path/"terrain.csv"
    path.write_text("id,e_m,n_m,z_m\n"+"".join(
        f"{i*11+j+1},{i*10-30},{j*10-20},{100+grade*(i*10-48)}\n"
        for i in range(11) for j in range(11)), encoding="utf8")
    cfg = dict(name="혼합", crs="합성", datum="합성", site=False, layer="", interval=20,
               left=10.25, right=10.25, cross=0, pavement=0, start_z=99, end_z=99 if grade else 101,
               reverse=False, terrain=dict(kind="tin", max_edge_m=30, max_slope_deg=70),
               plan=dict(start_sta_m=0, ips=alignment(radius)))
    doc = design_start.create(tmp_path, None, design_start.read_surface(path), cfg)
    state = detailed(doc)
    stations = [r["station_m"] for r in doc.baseline["sections"]]
    plan = automatic(build_road_alignment(alignment(radius)), stations, width=7.75)
    state.project["cross_detail"].update(rates=plan.rows, rounding_m=0 if grade else 1)
    if auto:
        state.project["cross_detail"]["auto_gutter"] = True
    for edge in state.project["templates"]["기본"]["edges"].values():
        edge["slope"]["max_width_m"] = 8 if grade else 2.96 if auto else 5
    folder, _ = doc.save(state, tmp_path)
    return saved(folder/"history.json")


@pytest.mark.parametrize("grade,cuts,changes", [(0, 9, 2), (.045, 18, 1)])
def test_mixed(tmp_path, grade, cuts, changes):
    road = mixed(tmp_path, grade)
    plan, cross = "계획평면도", "횡단면도"
    options = {kind: defaults(kind) for kind in (plan, cross)}
    cfg = options[plan]
    assert not road.detail_table
    section = road.draw(cross, options[cross])
    assert len(section.space.query('LWPOLYLINE[layer=="땅깎기선"]')) == cuts
    assert len(section.space.query('LWPOLYLINE[layer=="흙쌓기선"]')) == 22-cuts
    old = road.draw(plan, cfg, layout=14)
    plot = road.draw(plan, cfg)
    assert plot.layout == 16
    def count(p):
        return len(p.space.query('LINE[layer=="절토사면" | layer=="성토사면"]'))
    assert count(old) < count(plot) == 72
    assert any("사면 전환" in s for s in plot.issues)
    def gutters(p):
        return list(p.space.query('LWPOLYLINE[layer=="L형측구1"]'))
    original = gutters(road.draw(plan, replace(cfg, rp_detail=False)))
    assert [len(e) for e in gutters(old)] == [len(e) for e in original] == [78, 78]
    pieces = gutters(plot)
    assert len(pieces) == 4
    for i, full in enumerate(original):
        source = [complex(*xy) for xy in full.get_points("xy")]
        parts = [[source.index(complex(*xy)) for xy in e.get_points("xy")] for e in pieces[2*i:2*i+2]]
        assert set(parts[0]) & set(parts[1])
        intervals = sorted((min(a, b), max(a, b)) for part in parts for a, b in zip(part, part[1:]))
        assert intervals[0][0] == 0 and intervals[-1][1] == len(source)-1
        assert all(x[1] == y[0] for x, y in zip(intervals, intervals[1:]))
        assert all(road_gutter._within(source, a, b, .125) for a, b in intervals)
    transitions = dict(road_detail_plot._crossings(road.rows))
    assert len(transitions) == changes
    for step in (1., 50.):
        layer = road.draw(plan, replace(cfg, plan_step=step)).space.query('*[layer=="절성토경계"]')
        for (s, side), t in transitions.items():
            j = next(i for i, r in enumerate(road.rows) if r["axis_station_m"] == s)
            end = road.rows[j+1]["axis_station_m"]
            pos = road.line.at(s+t*(end-s))
            point = road_detail_plot._xy(pos, (-1 if side == 0 else 1)*12.04)
            assert any(dist(point, xy) < 1e-8 for e in layer.query("LWPOLYLINE") for xy in e.get_points("xy"))
            assert any(dist(point, tuple(e.dxf.start)[:2]) < 1e-8 for e in layer.query("LINE"))
    folder, _ = road.publish(tmp_path, options)
    assert check(folder, road).same


def test_separate_gutters(tmp_path):
    road = mixed(tmp_path, 0, radius=18, auto=True)
    details = [r["cross_detail"] for r in road.rows]
    assert [len(r["gutters"]) for r in details] == [20]*6+[10]+[0]*4
    assert sum(side["cut"] for r in details for side in r["slopes"]) == 9
    assert not details[5]["slopes"][0]["cut"]
    assert details[5]["gutters"][9][-1] == pytest.approx([-11.420686, 100], abs=2e-6)
    left, right = details[6]["slopes"]
    assert left["bare"] and left["vertical"] and not right.get("bare")
    assert road.rows[6]["design"][1] == pytest.approx([-10.488594, 99.349519])
    assert road.rows[-1]["design"][-2] == pytest.approx([11.521455, 100.329570])
    assert not details[-1]["slopes"][1]["vertical"]
    options = {k: defaults(k) for k in ("계획평면도", "횡단면도")}
    plot, cross = (road.draw(k, cfg) for k, cfg in options.items())
    assert cross.sizes == [4, 5, 2]
    assert not any(r["notes"] for r in cross.layout_checks)
    assert len(cross.space.query('LWPOLYLINE[layer=="흙쌓기선"]')) == 22
    assert len(cross.space.query('LINE[layer=="측구구조물"]')) == 130
    assert len(cross.space.query('LINE[layer=="횡단계획선"]')) == 166
    assert [len(e) for e in plot.space.query('LWPOLYLINE[layer=="L형측구1"]')] == [19, 9]
    assert [len(e) for e in plot.space.query('LWPOLYLINE[layer=="절성토경계"]')] == [81, 81]
    for layer, count in (("절성토경계", 98), ("절토사면", 26), ("성토사면", 46)):
        assert len(plot.space.query(f'LINE[layer=="{layer}"]')) == count
    folder, _ = road.publish(tmp_path, options)
    assert check(folder, road).same


def test_breaks():
    points = [(i, 0) for i in range(9)]
    flags = [True, True, False, True, False, True, True, True, False]
    assert list(road_gutter.visible(points, flags, None)) == [points[:2][::-1], points[5:8][::-1]]
    runs = [points[::4]]
    assert list(road_gutter.visible(points, flags, runs)) == [points[:2][::-1], [points[7], points[5]]]
    assert not list(road_gutter.visible(points, [False]*9, None))


def test_gutter_option(doc, app, tmp_path, monkeypatch):
    from kpg.design_editor import DesignEditor
    from kpg.road_detail_dialog import DetailDialog
    monkeypatch.setattr("kpg.design_backup.location", lambda: tmp_path/"복구")
    editor = DesignEditor()
    editor._mount(doc)
    dialog = DetailDialog(editor)
    assert dialog.auto_gutter.isChecked()
    assert dialog.values().project["cross_detail"]["auto_gutter"]
    dialog.auto_gutter.setChecked(False)
    dialog.accept()
    assert "auto_gutter" not in dialog.updated.project["cross_detail"]
    from PySide6.QtWidgets import QWidget
    original = QWidget()
    original.state = dialog.updated
    original.model = editor.model
    original.index = editor.index
    legacy = DetailDialog(original)
    assert not legacy.auto_gutter.isChecked()
    assert "auto_gutter" not in legacy.values().project["cross_detail"]
    legacy.active.setChecked(False)
    assert not legacy.auto_gutter.isEnabled()
    assert "cross_detail" not in legacy.values().project


def test_tin_slope_labels(tmp_path):
    road = mixed(tmp_path, .045, auto=True)
    kind = "횡단면도"
    plot = road.draw(kind, defaults(kind))
    assert not plot.native_detail
    assert not any(item["notes"] for item in plot.layout_checks)
    marks = plot.space.query('TEXT[layer=="인출문자"]')
    assert len(marks) == 2*len(road.rows)
    assert all(float(e.dxf.text.split("/")[-1]) > 90 for e in marks)
    assert any(len(e) > 2 for e in plot.space.query('LWPOLYLINE[layer=="지반선"]'))
