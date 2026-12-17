"""횡단면도 장별 번호, 배치 복원, 구 발행판 대조."""
import json

import pytest

from kpg.road_arrangement import Arrangements
from kpg.road_check import check
from kpg.road_check_dialog import LayoutReview
from kpg.road_plot import Options
from kpg.road_plot_dialog import Drawing, SheetNumbers, SheetSlot
from test_design_132 import app
from test_design_139 import src

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("text", ["1", "2,2,4", "1,2,", "1,2,0", "1.1,2,3", "1,2,999999"])
def test_reject_numbers(text):
    with pytest.raises(ValueError):
        Options(number_mode="수동출력", manual_numbers=text, number_offset=1).sheet_numbers(3)


def test_numbered_pages(src, tmp_path, app):
    cfg = Options(columns=1, per_column=1, number_mode="수동출력", manual_numbers="11, 15,17", number_offset=100)
    slots = Arrangements(src, tmp_path)
    slots.save(3, cfg, 1)
    assert slots.read(3) == (cfg, 1)
    w = Drawing(None, src, tmp_path, "횡단면도", 1, cfg)
    assert w.number_mode.shortcut().toString() == "Shift+F1"
    assert w.number_offset.shortcut().toString() == "Shift+F2"
    assert w.plot.numbers == [111,115,117]
    assert [p["drawing_number"] for p in w.plot.positions] == w.plot.numbers
    assert [e.dxf.text for e in w.plot.space.query("TEXT") if e.dxf.text.startswith("도면번호")] == [
        "도면번호 111", "도면번호 115", "도면번호 117"]
    d = LayoutReview(w, w.plot)
    assert d.table.item(1, 1).text() == "115"
    n = SheetNumbers(w, False)
    n.group.button(1).click()
    n.accept()
    assert n.cfg.sheet_numbers(3) == [101,102,103]
    n = SheetNumbers(w, True)
    n.offset.setValue(-11)
    n.accept()
    assert n.note.text() and n.cfg == cfg
    out, _ = src.publish(tmp_path, {"횡단면도":cfg})
    assert check(out, src).rows
    w.deleteLater()


def test_number_and_saved_list_agree(src, tmp_path, app, monkeypatch):
    from PySide6.QtWidgets import QDialog
    w = Drawing(None, src, tmp_path, "횡단면도", 0, Options())
    d = SheetSlot(w, [1, 3], False)
    d.number.setEditText("2")
    d.accept()
    assert not d.ok.isEnabled() and not d.result()
    d.number.setEditText("3")
    assert d.ok.isEnabled() and d.selected_number() == 3
    d.number.setCurrentIndex(1)
    d.number.setCurrentIndex(0)
    assert d.selected_number() == 1
    w.arrangements.save(1, Options(columns=1, per_column=1, number_mode="자동출력", number_offset=10), 1)
    monkeypatch.setattr(SheetSlot, "exec", lambda self: QDialog.Accepted)
    w.load_slot.trigger()
    assert "2쪽" in w.info.text() and "도면번호 12" in w.info.text()
    assert w.canvas.paper.x() == 840 and w.index == 1
    w.undo_layout.trigger()
    assert w.index == 0 and w.cfg == Options()
    w.deleteLater()


def test_legacy_150(src, tmp_path):
    out, record = src.publish(tmp_path, {"횡단면도":Options()})
    cfg = record["drawings"]["횡단면도"]["options"]
    for key in ("number_offset", "manual_numbers", "number_mode"):
        del cfg[key]
    (out/"cad.json").write_text(json.dumps(record), encoding="utf8")
    assert check(out, src).rows
