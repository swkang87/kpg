"""실측점과 처리 지형의 검토 순서, 차이 부호, 지도 연동 및 사본 재실행."""
import csv
import json
import os
from concurrent.futures import CancelledError
from dataclasses import replace
from threading import Event
from time import monotonic, sleep

import laspy
import numpy as np
from openpyxl import load_workbook
import pytest
import rasterio
from rasterio.transform import from_origin

from kpg.office_kit import run, summary
from kpg.precision import SECTION_FIELDS
from kpg.precision_files import Selection, prepare
from kpg.precision_grid import Grid, colors, common_extent, difference
from kpg.precision_report import example
from kpg.report import write_csv


pytestmark = pytest.mark.unit
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def pair(tmp_path):
    p = example(tmp_path/"점군").parent
    return Selection(p/"A.las", p/"B.las", "합성 정표고", p/"sections.csv", steps=(.25,))


def test_select_and_replay(tmp_path, pair):
    p = pair.first.parent
    data = pair.sections.read_text(encoding="utf-8-sig").encode("cp949")
    pair.sections.write_bytes(data)
    pick = replace(pair, checkpoints=p/"survey.csv", first_points=p/"A.csv", second_points=p/"B.csv", limit=.1)
    cfg, sources, extent = prepare(pick)
    assert cfg["epsg"] == 5187 and extent == [200000, 600000, 200012, 600008]
    assert len(sources) == 6
    out, result = run("files", tmp_path, config=pick)
    assert pair.sections.read_bytes() == data
    assert result["statistics"][1]["common"] == 3 and len(result["candidates"]) == 75
    assert {x["run"] for x in result["candidates"]} == {"Matic"}
    assert (out/"recheck.csv").read_bytes().startswith(b"\xef\xbb\xbf")
    wb = load_workbook(out/"precision.xlsx")
    assert wb["보완측량 후보"].max_row == 76
    assert wb["측점 검토"].max_row == 7
    assert wb["측점 검토"]["O1"].value == "구간 절토 차 (㎥)"
    assert wb["보완측량 후보"]["O2"].value == "높이차 기준 이상"
    assert str(tmp_path) not in json.dumps(result, ensure_ascii=False)
    moved = (out/"inputs").rename(tmp_path/"다시 계산")
    _, repeat = run("compare", tmp_path, config=moved/"compare.json")
    assert repeat == result


@pytest.mark.parametrize("changes, reason", [
    (dict(steps=(1., 1.)), "격자"), (dict(names=("KPG", "kpg")), "중복"), (dict(epsg=5186), "EPSG"),
    (dict(limit=-1.), "양수"), (dict(limit=.1, sections=None), "실측 횡단"), (dict(datum=""), "표고"),
])
def test_selection_guards(pair, changes, reason):
    with pytest.raises(ValueError, match=reason):
        prepare(replace(pair, **changes))


def test_do_not_mix_tables_or_same_file(pair, tmp_path):
    with pytest.raises(ValueError, match="서로 다른"):
        prepare(replace(pair, second=pair.first))
    p = pair.first.parent
    with pytest.raises(ValueError, match="모두 필요"):
        prepare(replace(pair, checkpoints=p/"survey.csv"))
    with pytest.raises(ValueError, match="서로 다른"):
        prepare(replace(pair, checkpoints=p/"survey.csv", first_points=p/"A.csv", second_points=p/"A.csv"))
    cancel = Event()
    with pytest.raises(CancelledError):
        run("files", tmp_path, config=pair, cancel=cancel, progress=lambda s: cancel.set())
    assert not list(tmp_path.glob("*precision*"))
    pair.sections.write_text("bad,table\n1,2", encoding="utf8")
    with pytest.raises(ValueError):
        run("files", tmp_path, config=pair)
    assert not list(tmp_path.glob("*precision*"))


def test_missing_first_and_independent_intervals(tmp_path, pair):
    cloud = laspy.read(pair.first)
    x, y = np.asarray(cloud.x), np.asarray(cloud.y)
    cloud.withheld[np.flatnonzero((x == 200000.125) & (y == 600002.125))] = 1
    z = np.asarray(cloud.z).copy()
    z[x == 200005.125] += .1
    z[x == 200010.125] -= .2
    cloud.z = z
    cloud.write(tmp_path/"결측.laz")
    out, r = run("files", tmp_path, config=replace(pair, second=tmp_path/"결측.laz"))
    order = r["ranking"][3:]
    assert [v["station"] for v in order] == ["S0", "S10", "S5"]
    assert order[0]["missing"] == len(r["candidates"]) == 1
    assert order[0]["point"] == "S0-20" and order[0]["delta_cut_m2"] is None
    assert order[-1]["status"] == "앞 측점 결측" and order[-1]["delta_cut_m3"] is None
    assert order[1]["peak_m"] == pytest.approx(.2)
    for key in ("cut", "fill"):
        assert order[1][f"delta_{key}_m3"] == pytest.approx(
            (order[1][f"delta_{key}_m2"] + order[2][f"delta_{key}_m2"])*2.5)
    assert r["terrain"][-1]["cut_m3"] is None and r["holds"]
    a, b = [Grid(out, layer).read([200000.125, 200010.125], [600002.125]) for layer in r["layers"]]
    diff = difference(a, b)
    assert np.isnan(diff[0, 0]) and diff[0, 1] == pytest.approx(-.2)


def test_same_station_both_faces(tmp_path, pair):
    with pair.sections.open(encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    middle = [dict(p, name=p["name"]+f, face=f) for f in ("before", "after") for p in rows[25:50]]
    write_csv(pair.sections, SECTION_FIELDS, rows[:25]+middle+rows[50:])
    out, r = run("files", tmp_path, config=pair)
    assert len(r["ranking"]) == 8 and not r["candidates"] and not (out/"recheck.csv").exists()
    assert all(v["delta_cut_m3"] == v["delta_fill_m3"] == 0 for v in r["ranking"] if v["face"] == "after")
    assert {v["face"] for v in r["ranking"] if v["station"] == "S5"} == {"before", "after"}


def _raster(path, west=200000, code=5187, masked=False):
    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=False):
        with rasterio.open(path, "w", driver="GTiff", count=1, width=3, height=2, dtype="int16",
                           transform=from_origin(west, 600002, 1, 1), crs=f"EPSG:{code}", nodata=-99) as dst:
            dst.update_tags(vertical_datum="합성 정표고")
            dst.write(np.array([[20, 22, 24], [2, 3, -99]], dtype=np.int16), 1)
            dst.scales = (.5,)
            dst.offsets = (10.,)
            if masked:
                dst.write_mask(np.array([[0, 255, 255], [255, 255, 0]], dtype=np.uint8))
    return path


def test_two_native_grids_and_masks(tmp_path):
    a = _raster(tmp_path/"원본.tif")
    b = _raster(tmp_path/"수정.tif", 200001, masked=True)
    out, r = run("files", tmp_path, config=Selection(a, b, "합성 정표고"))
    assert not r["statistics"] and not r["terrain"] and "미산정" in summary(r)
    assert len(r["layers"]) == 2 and common_extent(*r["layers"]) == (200001, 600000, 200003, 600002)
    assert any(src["path"].endswith(".msk") for src in r["inputs"])
    a, b = [Grid(out, layer).read([200000.5, 200001.5, 200002.5], [600002, 600001, 600000])
            for layer in r["layers"]]
    assert np.isnan(b[0, :2]).all() and b[0, 2] == 21 and np.isnan(a[2]).all()
    assert np.isnan(a[1, 2]) and a[0, 1] == 21
    diff = difference(a, b)
    assert diff[0, 2] == -1 and diff[1, 1] == -.5
    assert np.isfinite(diff).sum() == 2
    assert colors(diff, -1., 1., delta=True)[0, 2].tolist() == [45, 140, 248]
    _, rerun = run("compare", tmp_path, config=out/"inputs"/"compare.json")
    assert r == rerun


def test_no_silent_crs_or_datum_conversion(tmp_path, pair):
    t = tmp_path/"실험.tif"
    with pytest.raises(ValueError, match="겹치지"):
        prepare(replace(pair, second=_raster(t, 200020)))
    with pytest.raises(ValueError, match="좌표계"):
        prepare(replace(pair, second=_raster(t, code=5186)))
    with pytest.raises(ValueError, match="표고 기준"):
        prepare(replace(pair, second=_raster(t), datum="다른 표고"))


def test_picker_and_map_navigation(tmp_path, pair):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from kpg.office_dialog import OfficeDialog
    from kpg.precision_picker import Picker

    app = QApplication.instance() or QApplication([])
    p = Picker(previous=pair)
    p.verify.click()
    assert p.use.isEnabled() and p.pick.epsg == 5187
    p.limit.setText(".1")
    assert not p.use.isEnabled() and p.pick is None
    p.verify.click()
    d = OfficeDialog()
    d.fields["output"].setText(str(tmp_path))
    d.show()

    def launch(selected):
        d.selection = selected
        d.start.click()
        end = monotonic()+45
        while d.job and monotonic() < end:
            app.processEvents()
            sleep(.005)
        app.processEvents()
        assert not d.job and d.folder, d.log.toPlainText()

    try:
        launch(p.pick)
        d.run_box.setCurrentIndex(1)
        d.review.selectRow(1)
        assert "S5" in d.detail.text() and len(d.chart.rows) == 25
        d.jump.click()
        app.processEvents()
        maps = d.maps.maps
        assert maps.extent and maps.limit == pytest.approx(.1)
        assert d.maps.first.currentIndex() == 0 and d.maps.second.currentIndex() == 1
        assert "+0.100" not in d.maps.point.text() and "차 0.100" in d.maps.point.text()
        xy = (200005.125, 600002.125)
        panel = maps.panels()[0]
        pos = maps.screen(*xy, panel)
        scale = maps.scale
        maps.zoom(.5, pos, panel)
        assert maps.scale < scale and maps.world(pos, panel) == pytest.approx(xy, abs=1e-8)
        for rect in maps.panels():
            assert maps.world(maps.screen(*xy, rect), rect) == pytest.approx(xy, abs=1e-8)
        d.maps.second.setCurrentIndex(0)
        assert maps.extent is None and "서로 다른" in d.maps.position.text()
        launch(replace(pair, sections=None))
        assert not d.preview.isTabVisible(0) and d.preview.isTabVisible(1)
        assert maps.extent and not maps.station_points and maps.focus is None
    finally:
        d.close()
        p.close()
