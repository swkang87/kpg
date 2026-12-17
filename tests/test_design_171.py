"""기본 배치, 마지막 줄의 단면 이동, 장별 발행과 저장판 복원."""
from copy import deepcopy
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from kpg.road_check import check
from kpg.road_plot import defaults
from kpg.road_plot_dialog import Basic, Drawing
from test_design_132 import app
from test_design_139 import src, coords
from test_design_158 import KIND

pytestmark = pytest.mark.unit


def test_basic_controls(app, src):
    d = Basic(None, src, KIND, 0, defaults(KIND))
    for key, n in (("columns", 1), ("per_column", 2)):
        box, toggle = d.inputs[key], d.automatic[key]
        assert toggle.isChecked() and not box.isEnabled() and not box.value()
        toggle.click()
        d.accept()
        assert not d.result() and box.isEnabled()
        box.setValue(n)
        toggle.click()
        assert not box.isEnabled()
        toggle.click()
    d.accept()
    assert d.result() and d.cfg.rp_gap is None
    p = src.draw(KIND, d.cfg)
    assert p.columns == 2 and p.sizes == [2, 1]
    assert src.draw(KIND, replace(d.cfg, wrap_last=False)).columns == 1
    assert src.draw(KIND, replace(d.cfg, number_mode="자동출력")).numbers == [1, 2]
    d.deleteLater()


def test_auto_is_per_section_and_never_changes_input(src):
    for r in src.rows:
        r["entered_ground"] = [(x, 100.) for x in (-6, -3, 0, 3, 6)]
    row = src.rows[1]
    row["design"] = row["surface"] = [(x, 99.2) for x in (-3, 0, 3)]
    orig = deepcopy(src.rows)
    cfg = defaults(KIND)
    p = src.draw(KIND, cfg)
    assert coords(p.doc, "횡단계획선")[1][0] == pytest.approx((371, 313))
    assert [e.dxf.end.y for e in p.space.query('LINE[layer=="횡단계획선"]')][2:4] == pytest.approx([291, 291])
    assert src.rows == orig
    for old in (src.draw(KIND, cfg, layout=7), src.draw(KIND, replace(cfg, rp_gap=False)),
                src.draw(KIND, replace(cfg, horizontal=200))):
        assert all("left_gap_mm" not in pos for pos in old.positions)
    row["design"] = [(-3, 99), (0, 99.2), (3, 99)]
    assert [pos.get("left_gap_mm") for pos in src.draw(KIND, cfg).positions] == [.5, None, .5]


@pytest.mark.parametrize("start", [0, 30])
def test_sheet_boundary_and_roundtrip(app, src, tmp_path, start):
    cfg = replace(defaults(KIND), number_mode="자동출력" if start else "출력안함", number_offset=start)
    w = Drawing(None, src, tmp_path, KIND, 1, cfg)
    orig = deepcopy(src.rows)
    w.pick_cell(1)
    w.remove_section.trigger()
    assert w.plot.sizes == [2, 1] and w.plot.columns == 1
    assert w.plot.numbers == ([30, 31] if start else [])
    assert w.index == 1 and w.canvas.selected == 1
    split = w.cfg
    w.turn_sheet(1)
    assert w.index == 2 and w.pages.currentIndex() == 1
    w.arrangements.save(1, w.cfg, w.index)
    assert w.arrangements.read(1) == (split, 2)
    w.undo_layout.trigger()
    assert w.cfg == cfg and w.index == 1 and w.canvas.selected == 1
    w.redo_layout.trigger()
    assert w.cfg == split and w.index == 2 and w.canvas.selected == 2
    reports = [check(src.publish(tmp_path, {KIND: conf})[0], src).report
               for conf in [cfg, split, *(src.single_sheet(split, w.plot, i) for i in (1, 2))]]
    assert all(x["table"]["totals"] == reports[0]["table"]["totals"] for x in reports)
    assert [p["station"] for x in reports[2:] for p in x["drawings"][KIND]["positions"]] == [0, 10, 20]
    assert reports[3]["drawings"][KIND]["positions"][0].get("drawing_number") == (31 if start else None)
    w.turn_sheet(-1)
    w.pick_cell(1)
    w.add_section.trigger()
    assert w.plot.sizes == [3] and w.plot.positions[-1]["page"] == 1
    assert src.rows == orig
    w.deleteLater()


def test_custom_order_across_manual_pages(app, src, tmp_path):
    src.rows[1]["face"] = "before"
    src.rows.append(dict(src.rows[1], face="after"))
    src.rows.append(dict(src.rows[0], station_m=13.))
    cfg = replace(defaults(KIND), selection=[0, 1, 3, 4, 2], columns=1, per_column=3,
                  number_mode="수동출력", manual_numbers="7,32")
    w = Drawing(None, src, tmp_path, KIND, 1, cfg)
    w.pick_cell(1)
    w.transfer(-1)
    assert w.plot.sizes == [2, 3]
    assert [(p["station"], p["face"], p["drawing_number"]) for p in w.plot.positions] == [
        (0, "single", 7), (10, "before", 7), (10, "after", 32), (13, "single", 32), (20, "single", 32)]
    w.transfer(1)
    w.transfer(1)
    assert w.plot.sizes == [4, 1] and w.plot.numbers == [7, 32]
    w.transfer(1)
    assert w.plot.sizes == [4, 1] and "1~4단면" in w.info.text()
    w.refresh(replace(cfg, selection=[0, 1, 3, 4]))
    w.pick_cell(1)
    w.transfer(1)
    assert w.plot.sizes == [3, 1] and "수동출력" in w.info.text()
    assert w.plot.numbers == [7, 32]
    w.deleteLater()


def test_wide_ground_click(app, src, tmp_path):
    src.rows[0]["entered_ground"] = [(-15, 100), (0, 100), (15, 100)]
    w = Drawing(None, src, tmp_path, KIND, 0, defaults(KIND))
    w.show()
    app.processEvents()
    c = w.canvas
    pos = w.plot.positions[0]
    point = c.mapFromScene(pos["center_x"]+149, -pos["ground_y"])
    QTest.mouseClick(c.viewport(), Qt.LeftButton, pos=point)
    assert c.selected == 0
    w.deleteLater()
