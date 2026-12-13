"""직원이 만든 지형 결과를 설계와 저장판의 토적표·도면까지 전달한다."""
from pathlib import Path
from time import monotonic, sleep

import pytest
import numpy as np

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")
pytest.importorskip("contourpy")
import laspy
from pyproj import CRS
from PySide6.QtWidgets import QApplication, QDialog
from PySide6.QtGui import QDesktopServices

from kpg import design_history, design_start, design_start_dialog, field_tasks, terrain
from kpg.design_editor import DesignEditor
from kpg.field_dialog import Results, Settings
from kpg.field_grid import cloud_estimate, sample_estimate
from kpg.tin import MAX_NODES

pytestmark = pytest.mark.unit


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def cloud(path, cols, rows, *, sparse=False):
    header = laspy.LasHeader(point_format=7, version="1.4")
    header.scales = np.full(3, .001)
    header.add_crs(CRS.from_epsg(5187))
    points = laspy.LasData(header)
    x, y = np.meshgrid(np.arange(cols), np.arange(rows))
    points.x = x.ravel() * .25 + .125 - 1
    points.y = y.ravel() * .25 + .125 - 1
    points.z = np.full(x.size, 30.)
    points.classification = np.where((x.ravel() == 3) & sparse, 5, 2).astype(np.uint8)
    points.write(path)
    return path


@pytest.mark.parametrize("width,height,minimum", [(264, 184, None), (250, 200, None), (480, 280, .42)])
def test_header_preview_uses_grid_origin_and_rounds_up(tmp_path, width, height, minimum):
    source = cloud(tmp_path/"격자.las", width, height)
    with laspy.open(source) as f:
        w, h, step = cloud_estimate(f.header, .25)
        assert (w, h, step) == (width, height, minimum)
        if step:
            assert w*h == 134400
            for i in range(25, round(step*100)):
                a, b = terrain.grid_layout(f.header, i/100)[-2:]
                assert a*b > MAX_NODES
            a, b = terrain.grid_layout(f.header, step)[-2:]
            assert a*b <= MAX_NODES
    assert terrain._grids(source, .25, 2, None)[3].shape == (height, width)


def test_guide_requires_click_and_accounts_for_last_row(app, tmp_path):
    view = Settings(None, "terrain", cloud(tmp_path/"점군.las", 480, 280))
    resolution, guide = view.values["resolution"], view.grid_guide
    resolution.setText("0.25")
    guide.refresh()
    assert "134,400" in guide.info.text() and resolution.text() == "0.25"
    assert guide.suggestion is None and guide.use.isHidden()
    assert "작업 범위" in guide.info.text() and "삼각망" in guide.info.text()
    assert resolution.text() == "0.25"
    resolution.setText("nan")
    guide.refresh()
    assert guide.suggestion is None and "134,400" not in guide.info.text()
    assert sample_estimate(480, 280, 1) == (134400, 2)
    assert sample_estimate(480, 280, 2) == (241*141, None)
    assert sample_estimate(480, 280, 1, 40000) == (40000, None)
    view.close()


def test_results_transfer_surface_and_confirm_datum(app, tmp_path, monkeypatch):
    source = cloud(tmp_path/"분류.las", 32, 24, sparse=True)
    output = tmp_path/"우리 결과"
    folder = field_tasks.execute("terrain", output, inputs=dict(source=source), options=dict(resolution=.25))
    result = Results(None, "지형", folder)
    assert result.continue_button
    seen = []

    def settings(d):
        seen.append(d.command)
        assert d.paths["source"].text() == str(folder/"dtm.tif")
        assert d.paths["output"].text() == str(output.resolve())
        assert d.values["epsg"].text() == "5187" and not d.values["datum"].text()
        d.grid_guide.refresh()
        assert "744점" in d.grid_guide.info.text()
        d.values["datum"].setText("연습 기준")
        d.accept()
        return d.result()

    monkeypatch.setattr(Settings, "exec", settings)
    result.continue_button.click()
    limit = monotonic()+40
    while result.job:
        app.processEvents()
        sleep(.01)
        assert monotonic()<limit
    nxt = result.findChild(Results)
    assert seen == ["tin"] and nxt is not None, result.message.text()
    assert nxt.command == "tin" and nxt.continue_button
    path = nxt.folder/"terrain.kpgtin"

    def inspect(d):
        while d.job:
            app.processEvents()
            sleep(.01)
            assert monotonic()<limit
        assert d.surface.path == path and d.crs.text() == "EPSG:5187"
        assert d.datum.text() == "연습 기준" and d.stage.currentData() is None
        assert not d.reviewer.text() and not d.reason.text()
        seen.append("설계")
        return QDialog.Rejected

    monkeypatch.setattr(design_start_dialog.StartDialog, "exec", inspect)
    nxt.continue_button.click()
    assert seen == ["tin", "설계"]
    expected = nxt.hashes["terrain.kpgtin"]
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="변경"):
        design_start.read_surface(path, expected=expected)
    nxt.close()
    result.close()


@pytest.mark.parametrize("site", [True, False])
def test_open_saved_outputs_as_a_group(app, tmp_path, monkeypatch, site):
    from kpg.plan_base import BaseMap
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    a, b = design_start.example(tmp_path/"연습")
    base, surface = BaseMap(a), design_start.read_surface(b)
    cfg = dict(site=site, name="합성 과업", crs="합성 직교좌표", datum="연습 기준",
               interval=10, terrain=dict(kind="tin", max_edge_m=30, max_slope_deg=70),
               blocks=[dict(id="B1", elevation_m=29.5, boundary=next(design_start.boundaries(base))[1])],
               direction="east", margin=0, points=[], layer="도로 중심선", reverse=False,
               start_z=30, end_z=30, left=3, right=3, pavement=.25, cross=0)
    doc = design_start.create(tmp_path, base, surface, cfg)
    folder, _ = doc.save(doc.initial, tmp_path)
    opened = []

    def dispatch(url):
        name = Path(url.toLocalFile()).name
        opened.append(name)
        return name!="ledger.xlsx"

    monkeypatch.setattr(QDesktopServices, "openUrl", dispatch)
    dlg = DesignEditor()
    restored = design_history.open_folder(folder)
    dlg._mount(restored[0], (folder, restored))
    assert dlg.outputs.isEnabled()
    dlg.outputs.click()
    names = ["ledger.xlsx", "site.dxf", "site_profile.dxf"] if site else ["ledger.xlsx", "road.dxf"]
    assert opened == names+["output"]
    dlg.note.setText("다음 판")
    assert not dlg.outputs.isEnabled()
    dlg.note.clear()
    (folder/"output"/names[-1]).write_bytes(b"changed")
    opened.clear()
    dlg.outputs.click()
    assert not opened and "변경" in dlg.notice.text()
    dlg.close()
