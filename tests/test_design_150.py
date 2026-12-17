"""같은 저장판의 횡단면도 배치와 선택한 측점을 복원한다."""
from dataclasses import replace
import json

import pytest
from PySide6.QtWidgets import QDialog

from kpg.road_arrangement import Arrangements
from kpg.road_plot import Options
from kpg.road_plot_dialog import Drawing, SheetSlot
from test_design_132 import app
from test_design_139 import src

pytestmark = pytest.mark.unit


def test_slots(src, tmp_path):
    slots = Arrangements(src, tmp_path)
    cfg = Options(columns=1, per_column=1, grid=True)
    assert not slots.numbers()
    for n in [0, 1000, True]:
        with pytest.raises(ValueError):
            slots.save(n, cfg, 0)
    with pytest.raises(ValueError):
        Arrangements(src, src.path.parent).save(1, cfg, 0)
    slots.save(999, cfg, 1)
    with pytest.raises(ValueError, match="이미 저장"):
        slots.save(999, replace(cfg, grid=False), 0)
    assert slots.numbers() == [999]
    assert Arrangements(src, tmp_path).read(999) == (cfg, 1)
    path = slots.root/"999.json"
    data = json.loads(path.read_bytes())
    data["record"]["index"] = 0
    path.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(ValueError, match="내용"):
        slots.read(999)
    src.path.write_bytes(src.path.read_bytes()+b" ")
    with pytest.raises(ValueError, match="원본"):
        slots.save(1, cfg, 0)


def test_slot_dialog(src, tmp_path, app, monkeypatch):
    cfg = Options(columns=1, per_column=1, first=1, last=2, grid=True)
    w = Drawing(None, src, tmp_path, "횡단면도", 2, cfg)
    assert w.store_slot.shortcut().toString() == "F2" and w.load_slot.shortcut().toString() == "F3"
    d = SheetSlot(w, [1, 3], True)
    assert d.number.value() == 2
    d.number.setValue(1)
    assert not d.ok.isEnabled()
    monkeypatch.setattr(SheetSlot, "exec", lambda dialog: QDialog.Rejected)
    w.store_slot.trigger()
    assert not w.arrangements.numbers()
    monkeypatch.setattr(SheetSlot, "exec", lambda dialog: QDialog.Accepted)
    w.store_slot.trigger()
    w.refresh(Options(), index=0)
    w.load_slot.trigger()
    assert w.stations.currentData() == 2 and w.cfg == cfg
    assert len(w.plot.positions) == 2
    w.deleteLater()
