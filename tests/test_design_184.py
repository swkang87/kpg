"""반경표·반향곡선 접속, 외부 도면을 읽지 않는 측구와 장별 사면선."""
from dataclasses import replace

import pytest

from designcore.alignment import build_road_alignment
from designcore.crown_table import radius_peak
from designcore.superelevation import automatic
from kpg import design_start
from kpg.road_check import check
from kpg.road_plot import defaults
from test_design_132 import app
from test_design_139 import saved
from test_design_182 import detailed, doc
from test_design_183 import axis

pytestmark = pytest.mark.unit


def test_level_keeps_flat_cut():
    from designcore.ground_features import clip
    from designcore.model import Point

    a, b = Point(-15, 100.), Point(-9.023075681533566, 100.)
    assert clip([a, b], -13.475, -10)[0].elevation_m == 100.
    assert clip([a, Point(b.offset_m, 100.00000001)], -13.475, -10)[0].elevation_m > 100.


def test_rates():
    assert [radius_peak(r, 20, 6) for r in (15, 18, 24.999, 25, 35, 65, 110, 200)] == [6, 6, 6, 5, 4, 3, 2, 0]
    assert [radius_peak(31, 20, m) for m in (6, 7, 8)] == [5, 5, 6]
    assert radius_peak(31, 30, 7) == 7
    for params in [(14, 20, 6), (30, 25, 6), (28, 20, 9), (float("inf"), 20, 7)]:
        with pytest.raises(ValueError):
            radius_peak(*params)
    line = build_road_alignment([dict(e_m=0, n_m=0), dict(e_m=300, n_m=0, radius_m=200),
                                 dict(e_m=300, n_m=300)])
    assert automatic(line, [150], width=4).rows[0][1:] == [-2, -2, -4, -4]
    assert automatic(line, [150], width=4, speed=40).rows[0][1:] == [-4, 4, -4, -3]


def test_reverse_ip():
    line = build_road_alignment(axis())
    stations = [0, 20, 49.6332, 60, line.end_sta_m]
    a = automatic(line, stations, width=7.75)
    b = automatic(line, stations, width=7.75, ratio=80, second_ratio=85)
    assert a.peaks == b.peaks == (6, 6)
    assert a.pivot == b.pivot == 49.6332
    assert a.transition == pytest.approx([10.1082, 89.1582])
    assert b.transition == pytest.approx([11.2707, 87.9957])
    assert b.rows[2][1:] == [0, 0, -4, -4]
    assert [r[1] for r in b.rows] == pytest.approx([4.509871, 4.634714, 0, -1.621392, -3.351987], abs=.00001)
    mirrored = build_road_alignment([dict(p, e_m=-p["e_m"]) for p in axis()], 100)
    c = automatic(mirrored, [100+s for s in stations[:-1]]+[mirrored.end_sta_m], width=7.75, ratio=80, second_ratio=85)
    assert c.pivot == 149.6332
    for row, (_, l, r, u, v) in zip(c.rows, b.rows):
        assert row[1:] == pytest.approx([r, l, v, u])
    assert automatic(line, [20], width=7.75, pivot=50).pivot == 50
    for options in (dict(pivot=25), dict(second_ratio=0), dict(speed=30), dict(ratio=120)):
        with pytest.raises(ValueError):
            automatic(line, [20], width=7.75, **options)


@pytest.fixture
def road(tmp_path):
    path = tmp_path/"terrain.csv"
    path.write_text("id,e_m,n_m,z_m\n"+"".join(
        f"{i*11+j+1},{i*10-30},{j*10-20},100\n" for i in range(11) for j in range(11)), encoding="utf8")
    cfg = dict(name="반향곡선", crs="합성", datum="합성", site=False, layer="", interval=20,
               left=10.25, right=10.25, cross=0, pavement=0, start_z=99, end_z=99, reverse=False,
               terrain=dict(kind="tin", max_edge_m=30, max_slope_deg=70),
               plan=dict(start_sta_m=0, ips=axis()))
    doc = design_start.create(tmp_path, None, design_start.read_surface(path), cfg)
    state = detailed(doc)
    stations = [r["station_m"] for r in doc.baseline["sections"]]
    state.project["cross_detail"]["rates"] = automatic(build_road_alignment(axis()), stations, width=7.75).rows
    for edge in state.project["templates"]["기본"]["edges"].values():
        edge["slope"]["max_width_m"] = 2.96
    folder, _ = doc.save(state, tmp_path)
    return saved(folder/"history.json")


def test_automatic_dialog(doc, app, tmp_path, monkeypatch):
    from copy import deepcopy

    from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit
    from kpg.design_editor import DesignEditor
    from kpg.road_detail_dialog import DetailDialog
    monkeypatch.setattr("kpg.design_backup.location", lambda: tmp_path/"복구")
    editor = DesignEditor()
    editor._mount(doc)
    d = DetailDialog(editor)
    d.state = deepcopy(d.state)
    d.state.alignment["ips"] = axis()
    for side in ("left", "right"):
        d.state.project["templates"]["기본"][side]["width_m"] = 10.25

    def ok(dlg):
        inputs = {w.accessibleName(): w for w in dlg.findChildren(QLineEdit)}
        assert any("10.1082" in label.text() for label in dlg.findChildren(QLabel))
        inputs["두 번째 IP 접속설치율 1 /"].setText("85")
        inputs["접속설치율 1 /"].setText("80")
        assert any("11.2707" in label.text() for label in dlg.findChildren(QLabel))
        dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
    monkeypatch.setattr(QDialog, "exec", ok)
    d.calc.click()
    assert d.plan_inputs["pivot"] == ""
    assert d.values().project["cross_detail"]["rates"][2][1] == pytest.approx(4.634714, abs=.00001)
    d.reject()
    assert "cross_detail" not in editor.state.project
    editor.close()


def test_native(road, tmp_path, app):
    from kpg.road_plot_dialog import Basic
    plan, cross = "계획평면도", "횡단면도"
    opts = {k: defaults(k) for k in (plan, cross)}
    for k, cfg in opts.items():
        form = Basic(None, road, k, 0, cfg)
        assert form.rp_detail.isChecked()
        form.rp_detail.click()
        form.accept()
        assert form.cfg.rp_detail is False
        form.deleteLater()
    def gutters(cfg):
        return list(road.draw(plan, cfg).space.query('LWPOLYLINE[layer=="L형측구1"]'))
    g = gutters(opts[plan])
    full = gutters(replace(opts[plan], rp_detail=False))
    assert [len(e) for e in full] == [79, 79]
    assert [len(e) for e in g] == [3, 23, 2, 25]
    for i, (a, b) in enumerate(((g[0], g[1]), (g[2], g[3]))):
        assert tuple(a[-i][:2]) == tuple(b[-i][:2])
        original = set(map(tuple, full[i].get_points("xy")))
        assert set(map(tuple, a.get_points("xy")+b.get_points("xy"))) <= original
    assert len(gutters(replace(opts[plan], first=2))) == 2
    cfg = opts[cross]
    plot = road.draw(cross, cfg)
    assert plot.sizes == [4, 5, 2] and all(not r["notes"] for r in plot.layout_checks)
    assert road.draw(cross, replace(cfg, rp_detail=False)).sizes == [4, 4, 3]
    assert all(s["cut"] for r in road.rows for s in r["cross_detail"]["slopes"])
    for i, n in [(1, 16), (2, 2)]:
        page = road.draw(cross, road.single_sheet(cfg, plot, i))
        assert len(page.space.query('LWPOLYLINE[layer=="흙쌓기선"]')) == n
        assert len(page.space.query('LWPOLYLINE[layer=="땅깎기선"]')) == 2
    folder, _ = road.publish(tmp_path, opts)
    assert check(folder, road).same
