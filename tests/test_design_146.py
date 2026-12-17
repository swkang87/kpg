"""같은 저장판의 DXF와 도면 측점표, 원본 토적표의 범위·지문 대조."""
import csv
import json

import ezdxf
import pytest

from kpg import road_plot as plot
from kpg.report import sha256
from kpg.road_publication import check_stations, inspect_plot, stem
from test_design_132 import app
from test_design_134 import road
from test_design_139 import src, saved

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("name", ["", "../도면", "CON", "com1.dxf", "A:B", ".", "x|y", "?.dxf"])
def test_stem(name):
    with pytest.raises(ValueError):
        stem(name)


def test_partial(road, tmp_path):
    folder, _ = road.save(road.initial, tmp_path)
    source = saved(folder/"history.json")
    cfg = plot.Options(first=1, last=1)
    out, log = source.publish(tmp_path, {"횡단면도": cfg}, name="단면.DXF")
    assert log == json.loads((out/"cad.json").read_bytes())
    assert log["table"]["rows"] == 3 and log["table"]["included"] == 1
    assert log["table"]["totals"]["cut_m3"] == 120
    assert (out/"단면.dxf").is_file()
    assert sha256(out/"전구간토적표.xlsx") == sha256(folder/"output/ledger.xlsx")
    with (out/"도면측점표.csv").open(encoding="utf-8-sig") as f:
        records = list(csv.DictReader(f))
    assert [row["도면 포함"] for row in records] == ["제외", "포함", "제외"]
    assert records[1]["토사 채택(㎡)"] == "6.0"
    source.ledger.write_bytes(b"changed")
    with pytest.raises(ValueError, match="원본"):
        source.publish(tmp_path, {"횡단면도": cfg})
    assert list(tmp_path.glob("road-cad-*")) == [out]


def test_skip_and_duplicates(src):
    cfg = plot.Options(interval=20)
    p = src.draw("횡단면도", cfg)
    records = inspect_plot(src, p, cfg)
    assert [r["도면 포함"] for r in records] == ["포함", "제외", "포함"]
    assert records[1]["토사 채택(㎡)"] == 4.3
    p.positions.append(p.positions[-1])
    with pytest.raises(ValueError, match="중복"):
        inspect_plot(src, p, cfg)
    p.positions.clear()
    with pytest.raises(ValueError, match="출력 범위"):
        inspect_plot(src, p, cfg)
    with pytest.raises(ValueError, match="중복"):
        check_stations([src.rows[0]]*2)


def test_recheck_ledger(road, tmp_path):
    from kpg.road_publication import ledger
    folder, _ = road.save(road.initial, tmp_path)
    source = saved(folder/"history.json")
    source.rows[1]["design_z_m"] += 0.1
    with pytest.raises(ValueError, match="토적표"):
        ledger(source)


def test_output_forms(src, tmp_path):
    for form in plot.FORMS:
        out, log = src.publish(tmp_path, {"횡단면도": plot.Options(form=form)}, include_table=False)
        d = ezdxf.readfile(out/"횡단면도.dxf")
        assert bool(d.modelspace().query('*[layer=="표주요선"]')) == (form != "토적표없이")
        assert bool(d.modelspace().query('*[layer=="지반선"]')) == (form != "토적표만")
        assert "table" not in log and not list(out.glob("*.csv"))


def test_table_navigation_and_cancel(app, src, tmp_path, monkeypatch):
    from kpg.road_plot_dialog import Drawing, CheckTable, OutputForm, OutputName
    view = Drawing(None, src, tmp_path, "횡단면도", 1, plot.Options())
    sheet = CheckTable(view)
    sheet.grid.selectRow(2)
    sheet.accept()
    assert view.stations.currentData() == 2
    monkeypatch.setattr(OutputName, "exec", lambda d: (d.accept(), True)[1])
    monkeypatch.setattr(OutputForm, "exec", lambda d: False)
    view.save()
    assert view.folder is None and not list(tmp_path.glob("road-cad-*"))
    assert view.stations.currentData() == 2
    view.deleteLater()
