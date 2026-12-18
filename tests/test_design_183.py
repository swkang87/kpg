"""단일 원호, 반향곡선, 측구 분할, 토사 단면의 3공종과 CAD 참조 검증."""
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal

import pytest

from designcore.alignment import build_road_alignment
from designcore.superelevation import calculate
from kpg.road_check import check
from kpg.road_detail_items import FILE, FIELDS, ledger
from kpg.road_plot import defaults
from kpg.road_reference import GUTTER, read
from test_design_132 import app
from test_design_139 import saved
from test_design_182 import detailed, doc

pytestmark = pytest.mark.unit


def axis():
    return [dict(e_m=0, n_m=0), dict(e_m=0, n_m=18, radius_m=18, spiral_a_m=9),
            dict(e_m=35, n_m=36, radius_m=16), dict(e_m=35, n_m=54)]


def test_reverse():
    line = build_road_alignment(axis())
    rows = calculate(line, [0, line.curves[0].bc_m, 20, 49.6332, 60, line.end_sta_m],
                     width=7.75, pivot=49.6332)
    assert rows[0][1:] == pytest.approx([4.597525, -4.597525, -2.402475, -4.597525], abs=.00001)
    assert rows[1][1:] == [6, -6, -1, -6]
    assert rows[2][1] == pytest.approx(4.498399, abs=.00001)
    assert rows[3][1:] == [0, 0, -4, -4]
    assert rows[-1][1] == pytest.approx(-3.25339, abs=.00001)
    for pivot in (None, 25, 90, float("inf")):
        with pytest.raises(ValueError, match="0%"):
            calculate(line, [20], width=7.75, pivot=pivot)


def test_single():
    line = build_road_alignment([dict(e_m=0, n_m=0), dict(e_m=100, n_m=0, radius_m=20),
                                 dict(e_m=100, n_m=100)])
    c = line.curves[0]
    rows = calculate(line, [0, c.bc_m-10, c.bc_m, c.ec_m+10, line.end_sta_m], width=5, ratio=100)
    assert rows[0][1:] == rows[-1][1:] == [-2, -2, -4, -4]
    assert rows[1][1:] == rows[3][1:] == [-4, 4, -4, -3]
    assert rows[2][1:] == [-6, 6, -6, -1]
    with pytest.raises(ValueError):
        calculate(line, [1, 1], width=5)
    with pytest.raises(ValueError):
        calculate(line, [1], width=float("nan"))


@pytest.fixture
def road(doc, tmp_path):
    path, _ = doc.save(detailed(doc), tmp_path)
    return saved(path/"history.json")


def test_gutter(road, tmp_path):
    kind = "계획평면도"
    cfg = defaults(kind)
    ref = road.draw(kind, cfg).doc
    for line in list(ref.modelspace().query('LWPOLYLINE[layer=="L형측구1"]')):
        points = list(line.get_points("xy"))
        ref.modelspace().delete_entity(line)
        for pts in ([points[10], points[2], points[0]], [points[10], points[-1]]):
            ref.modelspace().add_lwpolyline(pts, dxfattribs={"layer": GUTTER})
    original = road.draw(kind, cfg)
    style = read(original, [ref])
    cfg = replace(cfg, detail_style=style)
    plot = road.draw(kind, cfg)
    lines = plot.space.query('LWPOLYLINE[layer=="L형측구1"]')
    assert [len(e) for e in lines] == [3, 2, 3, 2]
    assert lines[0][0][0] == 15
    folder, _ = road.publish(tmp_path, {kind: cfg})
    assert check(folder, road).same
    with pytest.raises(ValueError, match="측구선"):
        road.draw(kind, replace(cfg, plan_step=.5))
    style["runs"][1][1][0] += 1
    with pytest.raises(ValueError, match="누락"):
        road.draw(kind, cfg)
    ref.units = 4
    with pytest.raises(ValueError, match="단위"):
        read(original, [ref])


def test_cross(road, tmp_path):
    kind = "횡단면도"
    cfg = defaults(kind)
    original = road.draw(kind, cfg)
    assert original.doc.units == 6 and road.draw(kind, cfg, layout=12).doc.units == 4
    leaders = original.space.query('TEXT[layer=="인출문자"]')
    assert len(leaders) == 6 and all(e.dxf.text.endswith("/0.00") for e in leaders)
    detailed_form = road.draw(kind, replace(cfg, rp_table=False))
    assert all(e.dxf.text.endswith("/30.00") for e in detailed_form.space.query('TEXT[layer=="인출문자"]'))
    ref = road.draw(kind, cfg).doc
    line = ref.modelspace().query('LWPOLYLINE[layer=="땅깎기선"]')[0]
    line.dxf.layer = "흙쌓기선"
    style = read(original, [ref])
    cfg = replace(cfg, detail_style=style)
    plot = road.draw(kind, cfg)
    assert len(plot.space.query('LWPOLYLINE[layer=="흙쌓기선"]')) == 1
    many = replace(cfg, per_column=1, columns=1)
    sheet = road.single_sheet(many, road.draw(kind, many), 2)
    assert road.draw(kind, sheet).positions[0]["station"] == 10
    with pytest.raises(ValueError, match="사면"):
        road.draw(kind, replace(cfg, horizontal=200))
    assert all(s["cut"] for r in road.rows for s in r["cross_detail"]["slopes"])
    line.translate(.1, 0, 0)
    with pytest.raises(ValueError, match="사면"):
        read(original, [ref])
    folder, _ = road.publish(tmp_path, {kind: cfg})
    assert check(folder, road).same
    rows = road.detail_table
    assert len(rows) == 4
    for side, total in zip(FIELDS[3:6], FIELDS[6:]):
        a, b, c = [Decimal(row[side]) for row in rows[:-1]]
        assert Decimal(rows[-1][total]) == 5*(a+2*b+c)
    mixed = deepcopy(road.rows)
    mixed[0]["fill_m2"] = .01
    assert not ledger(road.project, mixed)
    (folder/FILE).write_text("검사", encoding="utf8")
    with pytest.raises(ValueError, match="공종별토적표"):
        check(folder, road)


def test_reopen_form(road, app, tmp_path):
    from kpg.road_plot_dialog import Basic, Drawing
    from kpg.road_publication_dialog import OutputName, CheckTable
    kind = "횡단면도"
    cfg = defaults(kind)
    w = Drawing(None, road, tmp_path, kind, 1, cfg)
    form = Basic(w, road, kind, 0, w.cfg)
    assert form.rp_table.isChecked()
    form.accept()
    w.refresh(form.cfg)
    assert w.cfg.rp_table and w.plot.doc.units == 6
    save = OutputName(w, False)
    assert "공종별" in save.table.text()
    table = CheckTable(w)
    assert "미산정" not in table.notice.text()
    assert table.rows[0]["토사 채택(㎡)"] == float(road.detail_table[0][FIELDS[3]])
    w.deleteLater()


def test_ip_dialog(doc, app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLineEdit
    from kpg.design_editor import DesignEditor
    from kpg.road_detail_dialog import DetailDialog
    monkeypatch.setattr("kpg.design_backup.location", lambda: tmp_path/"복구")
    editor = DesignEditor()
    editor._mount(doc)
    d = DetailDialog(editor)
    d.state = deepcopy(d.state)
    d.state.alignment["ips"] = axis()
    base = d.state.project["templates"]["기본"]
    for side in ("left", "right"):
        base[side]["width_m"] = 10.25
    def ok(dlg):
        dlg.findChildren(QLineEdit)[-1].setText("49.6332")
        dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
    monkeypatch.setattr(QDialog, "exec", ok)
    d.calc.click()
    assert d.plan_inputs["pivot"] == "49.6332", d.error.text()
    assert d.values().project["cross_detail"]["rates"][2][1] == pytest.approx(4.498399, abs=.00001)
    d.reject()
    assert "cross_detail" not in editor.state.project
    editor.close()
