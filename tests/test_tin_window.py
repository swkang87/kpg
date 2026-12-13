"""합성 지형의 원하는 셀만 사용하고 재개방·설계에서도 같은 위치를 유지한다."""
import json
from time import monotonic, sleep

import ezdxf
import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
pytest.importorskip("scipy")
from rasterio.transform import from_origin

from kpg import evidence, field_tasks, terrain_link, tin, tin_session, tin_window
from kpg.config import InputError
from kpg.report import sha256
from kpg.volume_methods_geometry import Surface

pytestmark = pytest.mark.unit
BOX = dict(min_e=200020, min_n=600020, max_e=200024, max_n=600023, margin=1)


def grid(folder, *, missing=()):
    path = folder/"넓은 지면.tif"
    z = np.full((280, 480), 30.)
    for r, c in missing:
        z[r, c] = np.nan
    with rasterio.open(path, "w", driver="GTiff", width=480, height=280, count=1,
                       dtype="float64", nodata=np.nan, crs="EPSG:5187",
                       transform=from_origin(200000, 600070, .25, .25)) as src:
        src.write(z, 1)
    return path


def calculate(src, options, **extra):
    return field_tasks.execute("tin", src.parent, inputs=dict(source=src, **extra),
                               options=dict(datum="연습", **options))


def test_crop_before_limit_preserves_original_and_reopens(tmp_path):
    src = grid(tmp_path)
    before = sha256(src)
    with pytest.raises(InputError, match="5만"):
        calculate(src, {})
    folder = calculate(src, BOX)
    rec = evidence.verify_result(folder)
    result = rec["summary"]
    assert result["work_area"] == [200019, 600019, 200025, 600024]
    assert (result["window_width"], result["window_height"]) == (24, 20)
    assert result["sampled_nodes"] == result["nodes"] == 480
    assert result["area_m2"] == pytest.approx(23*19*.25**2)
    assert result["clipped"] is False and rec["options"]["margin"] == 1
    assert set(field_tasks.read_preset("tin", folder/"settings.json")) == {"stride", "max_edge", "max_slope"}
    first = tin_session.open_result(folder)
    assert first.nodes["R185C77"] == (200019.125, 600023.875, 30.)
    assert first.nodes["R204C100"] == (200024.875, 600019.125, 30.)
    assert Surface.read(folder).area == pytest.approx(result["area_m2"])
    nodes, mesh, summary = terrain_link.read(folder/"terrain.kpgtin")
    assert nodes == first.nodes and mesh.link["work_area"] == result["work_area"]
    assert summary["grid_area_m2"] == pytest.approx(30.)
    newer = tin_session.rebuild(first, tmp_path, [], [])
    assert tin_session.open_result(newer).nodes == first.nodes
    assert sha256(src) == before


def test_crop_edge_centres_last_row_and_hole(tmp_path):
    src = grid(tmp_path, missing=[(186, 78)])
    opts = dict(min_e=200019.125, min_n=600019.125, max_e=200024.875, max_n=600023.875, stride=4)
    out = calculate(src, opts)
    record = evidence.verify_result(out)["summary"]
    # 마지막 행과 열을 더한 7열 × 6행. 표본 사이의 원본 결측 셀도 가로지를 수 없다.
    assert record["nodes"] == 42 and record["rejected_nodata"] > 0
    nodes, mesh, summary = terrain_link.read(out/"terrain.kpgtin")
    assert summary["nodata_m2"] == .0625
    assert set(("R185C77", "R204C100")) <= nodes.keys()
    assert not mesh.accepted.all()


@pytest.mark.parametrize("changes", [
    {"min_n": None}, {"min_e": float("nan")}, {"margin": -1}, {"max_n": 600019},
    {"min_e": 0, "max_e": 10}, {"max_e": 200020.2, "margin": 0},
])
def test_invalid_request_does_not_fall_back_to_whole_raster(tmp_path, changes):
    with pytest.raises(InputError):
        calculate(grid(tmp_path), BOX | changes)
    assert not list(tmp_path.glob("tin-*"))


def test_partial_crop_never_extrapolates_or_loses_origin(tmp_path):
    out = calculate(grid(tmp_path), BOX | {"min_e": 200000})
    stats = evidence.verify_result(out)["summary"]
    assert stats["clipped"] and stats["nodes"] == 100*20
    assert min(v[0] for v in tin_session.open_result(out).nodes.values()) == 200000.125


def test_edit_outside_window_rejected_and_csv_not_cropped(tmp_path):
    src = grid(tmp_path)
    plan = tmp_path/"편집.json"
    plan.write_text(json.dumps({"edits": [dict(kind="add", id="P", xyz=[200015, 600025, 31])]}))
    with pytest.raises(InputError, match="작업 범위 밖"):
        calculate(src, BOX, plan=plan)
    csv = tmp_path/"점.csv"
    csv.write_text("id,e_m,n_m,z_m\nA,1,2,3\n")
    with pytest.raises(InputError, match="GeoTIFF"):
        calculate(csv, BOX)


def test_stride_alignment_large_coordinate_and_non_square_cells():
    tr = from_origin(500000, 600000, .1, .2)
    w = tin_window.select(300, 200, tr, (500000.15, 599999.3, 500000.45, 599999.9))
    assert w == tin_window.Window(1, 0, 4, 4, False)
    with pytest.raises(InputError):
        tin_window.bounds({"margin": 3})


def test_prior_uncropped_settings_and_links_preserved(tmp_path):
    src = grid(tmp_path)
    out = calculate(src, dict(stride=5))
    opts = evidence.verify_result(out)["options"]
    assert set(opts) == {"stride", "datum", "epsg", "max_edge", "max_slope"}
    assert "work_area" not in terrain_link.read(out/"terrain.kpgtin")[1].link
    assert tin_session.open_result(out).nodes == tin._initial(src, "EPSG:5187", "연습", 5, None)[0]


def test_crop_nodata_at_sample_is_not_a_node(tmp_path):
    src = grid(tmp_path, missing=[(184, 76)])
    out = calculate(src, BOX)
    assert len(tin_session.open_result(out).nodes) == 479
    assert "R185C77" not in terrain_link.read(out/"terrain.kpgtin")[0]


@pytest.mark.parametrize("units", [ezdxf.units.M, 0])
def test_dxf_fills_fields_once_and_passes_map_to_design(tmp_path, units, monkeypatch):
    pytest.importorskip("PySide6")
    pytest.importorskip("qtawesome")
    from PySide6.QtWidgets import QApplication, QDialog, QFileDialog
    from kpg.field_dialog import Settings, Results
    from kpg.design_start_dialog import StartDialog
    app = QApplication.instance() or QApplication([])
    src = grid(tmp_path)
    dxf = tmp_path/"범위.dxf"
    drawing = ezdxf.new("R2010", units=units)
    drawing.modelspace().add_lwpolyline([(200020,600020), (200024,600020),
                                         (200024,600023), (200020,600023)], close=True)
    drawing.saveas(dxf)
    digest = sha256(dxf)
    form = Settings(None, "tin", src)
    form.paths["output"].setText(str(tmp_path))
    form.values["epsg"].setText("5187")
    form.values["datum"].setText("연습")
    form.grid_guide.refresh()
    assert "134,400" in form.grid_guide.info.text()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(dxf), ""))
    form.area.pick.click()
    end = monotonic()+45
    while form.area.job:
        app.processEvents()
        sleep(.01)
        assert monotonic() < end
    assert form.area.base.path == dxf
    form.values["margin"].setText("1")
    if not units:
        with pytest.raises(InputError, match="실제 단위"):
            form.parameters()
        form.area.metric_units.setChecked(True)
    form.grid_guide.refresh()
    assert "480점" in form.grid_guide.info.text() and form.grid_guide.use.isHidden()
    assert form.values["stride"].text() == "1"
    out = field_tasks.execute("tin", **form.parameters())
    dlg = Results(None, "삼각망", out, base=form.area.base)
    seen = []

    def inspect(start):
        while start.job:
            app.processEvents()
            sleep(.01)
            assert monotonic() < end
        seen.append((start.base.digest, start.surface.path, start.stage.currentData()))
        return QDialog.Rejected

    monkeypatch.setattr(StartDialog, "exec", inspect)
    dlg.continue_button.click()
    assert seen == [(digest, out/"terrain.kpgtin", None)]
    assert sha256(dxf) == digest
    form.paths["source"].setText(str(tmp_path/"다른.tif"))
    assert form.area.area() is None and form.area.base is None
    dlg.close()
    form.close()



def test_connected_dtm_counts_only_observations_inside_window(tmp_path):
    from kpg.terrain_link import encode_mask
    src = grid(tmp_path)
    observed = np.ones((280, 480), dtype=bool)
    observed[184, 76] = observed[0, 0] = False
    with rasterio.open(src, "r+") as ds:
        ds.set_band_description(1, "DTM")
        ds.update_tags(kpg_observed=encode_mask(observed), kpg_cloud_sha256="a"*64, ground_class=2,
                       gap_m=1, observed_cells=observed.size-2, interpolated_cells=2)
    out = calculate(src, BOX)
    _, mesh, stats = terrain_link.read(out/"terrain.kpgtin")
    assert stats["observed_pct"] == pytest.approx(100*479/480)
    assert stats["interpolated_m2"] == .0625
    assert stats["observed_m2"] == 479*.0625
    assert not terrain_link.original_only(mesh).all()


def test_cropped_manual_inputs_can_be_cleared(tmp_path):
    pytest.importorskip("PySide6")
    pytest.importorskip("qtawesome")
    from PySide6.QtWidgets import QApplication
    from kpg.field_dialog import Settings
    app = QApplication.instance() or QApplication([])
    form = Settings(None, "tin", grid(tmp_path))
    form.paths["output"].setText(str(tmp_path))
    for key, value in dict(BOX, datum="연습", epsg=5187).items():
        form.values[key].setText(str(value))
    form.grid_guide.refresh()
    assert "480점" in form.grid_guide.info.text()
    form.values["min_n"].clear()
    with pytest.raises(InputError, match="모두"):
        form.parameters()
    form.area.clear()
    form.grid_guide.refresh()
    assert "134,400" in form.grid_guide.info.text()
    assert all(form.parameters()["options"][k] is None for k in BOX)
    form.close()
    app.processEvents()
