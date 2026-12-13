"""현황도 대안 간 이동, 수동 편집 및 화면 저장 후 재계산."""

from time import monotonic, sleep

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from PySide6.QtWidgets import QApplication
from kpg.plan_base import BaseMap
from kpg.widen_dialog import WidenDialog
from kpg.widen_sample import sample_widen
from kpg.widen_task import verify

pytestmark = pytest.mark.unit


def _wait(dlg):
    end = monotonic() + 40
    while dlg.job and monotonic() < end:
        QApplication.processEvents()
        sleep(0.01)
    assert not dlg.job and dlg.result, dlg.status.text()


def test_select_manual_and_guard(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    spec = sample_widen(tmp_path)
    dlg = WidenDialog(BaseMap(tmp_path / "base.dxf"), spec)
    try:
        dlg.show()
        dlg.refresh()
        _wait(dlg)
        assert dlg.table.rowCount() == 5 and dlg.save.isEnabled()
        dlg.table.selectRow(2)
        assert dlg.canvas.result is dlg.views["C"]
        dlg.table.selectRow(4)
        original = dlg.points.text()
        dlg._undo()
        assert not dlg.save.isEnabled() and not dlg.table.rowCount()
        dlg._redo()
        assert original == dlg.points.text()
        for k in "BCDE":
            dlg.choices[k][0].setChecked(False)
        dlg.choices["A"][1].setText("1.6,2.5")
        dlg.refresh()
        _wait(dlg)
        assert dlg.adopt.isEnabled()
        dlg._adopt()
        dlg.refresh()
        _wait(dlg)
        assert not dlg.adopt.isEnabled()
        dlg.save_to(tmp_path)
        _wait(dlg)
        assert dlg.saved and dlg.issue.isEnabled(), dlg.status.text()
        a = verify(dlg.saved / "comparison.json")["options"]["A"]
        assert a["totals"]["removal_station_m3"] == pytest.approx(18 / 7)
    finally:
        dlg.close()
        dlg.deleteLater()
        app.processEvents()
