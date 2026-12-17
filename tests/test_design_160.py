"""새로운 줄수와 수동 도면번호 보호."""
from dataclasses import replace
import pytest

from kpg.road_plot_dialog import ColumnDialog, Drawing
from test_design_132 import app
from test_design_139 import src
from test_design_158 import PAIR, KIND

pytestmark = pytest.mark.unit


def test_new_count(app, src, tmp_path):
    w = Drawing(None, src, tmp_path, KIND, 0, PAIR)
    d = ColumnDialog(w)
    assert d.count.value() == 0 and w.basic.shortcut().toString() == "F7"
    d.count.setValue(4)
    d.accept()
    assert not d.result()
    for cols, expected in [(3,[1,1,1]), (2,[2,1]), (0,[3])]:
        d = ColumnDialog(w)
        d.count.setValue(cols)
        d.accept()
        w.refresh(d.cfg)
        assert w.plot.sizes == expected and w.plot.numbers == [18]
    w.refresh(replace(PAIR, per_column=1, columns=1, manual_numbers="1,2,3"))
    d = ColumnDialog(w)
    d.count.setValue(3)
    d.accept()
    assert not d.result() and "수동출력" in d.note.text() and w.plot.numbers == [1,2,3]
    w.deleteLater()
