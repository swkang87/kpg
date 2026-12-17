"""단위가 다른 합성 원도와의 겹침은 기준점이 일치할 때만 안내한다."""
import pytest
from PySide6.QtWidgets import QFileDialog

from kpg.road_check import insertion_note, insert_factors
from kpg.road_check_dialog import LayoutReview
from kpg.road_plot import Options, defaults
from kpg.road_plot_dialog import Drawing, CheckTable
from kpg.report import sha256
from test_design_132 import app
from test_design_139 import src

pytestmark = pytest.mark.unit


def test_selected_station_is_visible(app, src, tmp_path):
    w = Drawing(None, src, tmp_path, "횡단면도", 0, Options(columns=1, per_column=1))
    w.show()
    w.stations.setCurrentIndex(1)
    w.locate()
    assert "0+10.0000" in w.info.text() and "2/3쪽" in w.info.text()
    d = CheckTable(w)
    assert d.grid.columnWidth(0) > d.grid.fontMetrics().horizontalAdvance("0+200.0000 직후")
    w.close()
    w.deleteLater()


def test_insertion(app, src, tmp_path, monkeypatch):
    cfg = defaults("횡단면도")
    plot = src.draw("횡단면도", cfg)
    original = src.draw("횡단면도", cfg).doc
    original.units = 6
    path = tmp_path/"합성 원도.dxf"
    original.saveas(path)
    digest = sha256(path)
    d = LayoutReview(None, plot)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(path), ""))
    d.inspect_units()
    assert "외부 DXF 0.001 입력" in d.units_note.text()
    assert sha256(path) == digest and plot.doc.units == 4
    assert insert_factors(4) == (1, .001) and insert_factors(6) == (1000, 1)
    original.units = 4
    original.saveas(path)
    assert "외부 DXF 1 입력" in insertion_note(plot, path)
    original.units = 0
    original.saveas(path)
    d.inspect_units()
    assert "미확인" in d.units_note.text() and "기준점 일치" not in d.units_note.text()
    d.deleteLater()


@pytest.mark.parametrize("change", ["origin","center","scale","station","missing"])
def test_no_guess(src, tmp_path, change):
    cfg = defaults("횡단면도")
    plot = src.draw("횡단면도", cfg)
    external = src.draw("횡단면도", cfg)
    external.doc.units = 6
    path = tmp_path/"비교.dxf"
    if change == "origin":
        external.doc.header["$INSBASE"] = (10,0,0)
    elif change == "center":
        external.space.query('LINE[layer=="중심선"]')[0].translate(1,0,0)
    elif change == "missing":
        external.doc.header["$INSUNITS"] = 0
    else:
        e = next(e for e in external.space.query("TEXT")
                 if e.dxf.text == ("SCALE : 100" if change == "scale" else "0+10.0000"))
        e.dxf.text += "1"
    external.doc.saveas(path)
    assert "외부 DXF 0.001 입력" not in insertion_note(plot, path)
