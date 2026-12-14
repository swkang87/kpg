"""제품 원본 없이 사내 작업 기록과 비교 경로를 검증한다."""
import csv
import json
import os
from threading import Event
from concurrent.futures import CancelledError
from time import monotonic, sleep

import numpy as np
from openpyxl import load_workbook
import pytest
import rasterio
from rasterio.transform import from_origin

from kpg.__main__ import main
from kpg.evidence import read_record
from kpg.office_kit import run, summary
from kpg.precision import POINT_FIELDS
from kpg.precision_report import example
from kpg.report import write_csv


pytestmark = pytest.mark.unit
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_inventory(tmp_path):
    matic, rp = tmp_path/"사진 프로그램", tmp_path/"설계 프로그램"
    matic.mkdir()
    rp.mkdir()
    for name in ("도움말.chm", "EXE.DLL", "내보내기.laz", "token.ini", ".env", "my.lic", "user.pfx", "LICENSE"):
        (matic/name).write_bytes(b"no-read")
    (rp/"=3+2.xlsx").touch()
    (rp/"template").mkdir()
    (rp/"template"/"표준.dwt").touch()
    if os.name != "nt":
        (rp/"link").symlink_to(matic, target_is_directory=True)
        (rp/"linked.dwt").symlink_to(rp/"template"/"표준.dwt")
    folder, result = run("inventory", tmp_path/"결과", matic=matic, rp=rp)
    assert set(r["path"] for r in result["files"]) == {
        "도움말.chm", "EXE.DLL", "내보내기.laz", "LICENSE", "=3+2.xlsx", "template/표준.dwt"}
    assert len(result["steps"]) == 15
    assert result["steps"][4]["candidates"] == 1
    assert str(tmp_path) not in json.dumps(result, ensure_ascii=False)
    wb = load_workbook(folder/"inventory.xlsx")
    assert wb["작업 대응"]["L2"].value == "미확인"
    assert wb["첫 과업"]["G2"].value.startswith("=IF(AND(COUNT(D2:F2)=3")
    assert wb["첫 과업"].max_row == 25
    assert wb["도서 실기"]["H2"].value == "미확인"
    assert wb["독립 시험"].max_row == 9
    assert next(c for c in wb["자료 목록"]["C"] if c.value == "=3+2.xlsx").data_type == "s"
    assert read_record(folder/"inventory.json") == result
    assert (matic/"EXE.DLL").read_bytes() == b"no-read"
    with pytest.raises(ValueError, match="밖에"):
        run("inventory", rp/"new", rp=rp)
    assert not (rp/"new").exists()
    with pytest.raises(ValueError, match="겹칩니다"):
        run("inventory", tmp_path, matic=rp, rp=rp/"template")


def test_cli_blank_and_replay(tmp_path, capsys):
    args = ["--output", str(tmp_path/"사무실 연습")]
    assert main(["office-kit", "inventory", *args]) == 0
    inv = read_record(next(tmp_path.rglob("inventory.json")))
    assert inv["files"] == [] and all(s["candidates"] is None for s in inv["steps"])
    assert main(["office-kit", "demo", *args]) == 0
    config = next(tmp_path.rglob("compare.json"))
    assert main(["office-kit", "compare", "--config", str(config), *args]) == 0
    a, b = [read_record(p) for p in tmp_path.rglob("precision.json")]
    assert a == b
    assert "공통 검사점 3/3" in capsys.readouterr().out
    summary(a).encode("cp949")


def test_fresh_process_count_and_cleanup(tmp_path):
    folder, record = run("benchmark", tmp_path/"점군 시험", sizes=[2000])
    r, = record["runs"]
    assert r["points"] == 2000 and r["faces"] == 2*99*19 and r["area_m2"] == 99*19*.25
    assert r["peak_mib"] > 0 and r["elapsed_s"] >= r["tin_s"] > 0 and r["within_editor_limit"]
    assert sorted(p.name for p in folder.iterdir()) == ["benchmark.json", "benchmark.xlsx"]
    for sizes in ([], [5], [2000, 2000], [True]):
        with pytest.raises(ValueError):
            run("benchmark", tmp_path, sizes=sizes)


@pytest.mark.parametrize("mode", ["inventory", "benchmark", "demo"])
def test_cancel(tmp_path, mode):
    cancel = Event()
    cancel.set()
    with pytest.raises(CancelledError):
        run(mode, tmp_path, sizes=[2000], cancel=cancel)
    assert not list(tmp_path.iterdir())


def test_known_residuals_density_and_quantities(tmp_path):
    folder, r = run("demo", tmp_path)
    assert not r["holds"]
    a, b = r["statistics"]
    assert a["common"] == b["common"] == 3 and a["horizontal_rmse_m"] == 0
    assert b["bias_e_m"] == pytest.approx(.03)
    assert b["bias_n_m"] == pytest.approx(-.04)
    assert b["horizontal_rmse_m"] == pytest.approx(.05)
    assert b["vertical_rmse_m"] == pytest.approx(.1)
    assert all(row["ground_density_m2"] == 16 and row["area_m2"] == 96 for row in r["densities"])
    assert [row["cell_m"] for row in r["terrain"]] == [None, .25, .5, 1., .25, .5, 1.]
    base, fine, medium, coarse, shifted = r["terrain"][:5]
    for row in [base, fine, medium, coarse]:
        assert row["cut_m3"] == pytest.approx(6.625)
        assert row["fill_m3"] == pytest.approx(6.625)
    assert [row["max_abs_m"] for row in (fine, medium, coarse)] == pytest.approx([0, .2, .3])
    assert shifted["delta_cut_m3"] == pytest.approx(3.15625)
    assert shifted["delta_fill_m3"] == pytest.approx(-2.84375)
    assert shifted["net_m3"] == pytest.approx(.1*6*10)
    assert {row["surface"] for row in r["surfaces"]} == {"경계석", "측구", "포장", "나지"}
    wb = load_workbook(folder/"precision.xlsx")
    assert wb["지형과 토공량"]["K6"].value == pytest.approx(6.)
    for sheet in wb:
        assert sheet.freeze_panes == "B2" and sheet.auto_filter.ref


@pytest.fixture
def files(tmp_path):
    path = example(tmp_path/"대조 입력")
    return path, read_record(path)


def evaluate(files):
    path, cfg = files
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return run("compare", path.parent.parent/"결과", config=path)[1]


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def test_common_independent_only(files):
    path, cfg = files
    for k in ("sections", "resolutions_m", "bounds_m"):
        del cfg[k]
    for run_spec in cfg["runs"]:
        del run_spec["cloud"], run_spec["ground_class"]
    target = path.parent/"B.csv"
    rows = csv_rows(target)
    rows[1]["role"] = "gcp"
    write_csv(target, POINT_FIELDS, rows[:-1])
    record = evaluate(files)
    assert all(r["common"] == 1 for r in record["statistics"])
    assert record["holds"] and not record["terrain"]
    write_csv(target, POINT_FIELDS, rows[:2])
    record = evaluate(files)
    assert all(r["vertical_rmse_m"] is None for r in record["statistics"])
    assert "보류" in summary(record)
    write_csv(target, POINT_FIELDS, [rows[0], rows[0]])
    with pytest.raises(ValueError, match="중복"):
        evaluate(files)


@pytest.mark.parametrize("key,value", [
    ("datum", "다른 표고"), ("epsg", 5186), ("name", "합성 B"), ("ground_class", True),
    ("points", "../survey.csv"), ("points", "survey.csv"), ("cloud", "bad.bin"), ("extra", 1)])
def test_bad_inputs_do_not_publish(files, key, value):
    path, cfg = files
    cfg["runs"][0][key] = value
    with pytest.raises(ValueError):
        evaluate(files)
    assert not list((path.parent.parent/"결과").iterdir())


def test_crs_and_geometry(files):
    _, cfg = files
    for run_spec in [cfg, *cfg["runs"]]:
        run_spec["epsg"] = 5186
    with pytest.raises(ValueError, match="좌표계"):
        evaluate(files)
    for run_spec in [cfg, *cfg["runs"]]:
        run_spec["epsg"] = 4326
    with pytest.raises(ValueError, match="투영"):
        evaluate(files)
    cfg["resolutions_m"] = [.25, .25]
    with pytest.raises(ValueError, match="지면 격자"):
        evaluate(files)


def test_dtm_native_and_nodata(files):
    path, cfg = files
    for key in ("bounds_m", "resolutions_m", "checkpoints"):
        del cfg[key]
    first = cfg["runs"][0]
    cfg["runs"] = [dict(name="원본 표고", epsg=first["epsg"], datum=first["datum"], dtm="height.tif")]
    tif = path.parent/"height.tif"
    with rasterio.open(tif, "w", driver="GTiff", crs="EPSG:5187", dtype="int16", width=48, height=32,
                       transform=from_origin(200000, 600008, .25, .25), count=1, nodata=-9999) as dst:
        dst.write(np.full((32, 48), 3000, np.int16), 1)
        dst.scales = [.01]
        dst.update_tags(vertical_datum="다른 기준")
    with pytest.raises(ValueError, match="표고 기준"):
        evaluate(files)
    with rasterio.open(tif, "r+") as dst:
        dst.update_tags(vertical_datum=cfg["datum"])
    model = evaluate(files)["terrain"][1]
    assert model["valid"] == 75 and model["cut_m3"] == model["fill_m3"] == 0
    with rasterio.open(tif, "r+") as dst:
        grid = dst.read(1)
        grid[3, 0] = -9999
        dst.write(grid, 1)
    result = evaluate(files)
    assert result["holds"] and result["terrain"][1]["cut_m3"] is None
    assert result["terrain"][1]["valid"] == 74
    assert result["profiles"][75]["terrain_m"] is None


def test_gui_compare(tmp_path):
    pytest.importorskip("PySide6")
    pytest.importorskip("qtawesome")
    from PySide6.QtWidgets import QApplication
    from kpg.office_dialog import OfficeDialog
    app = QApplication.instance() or QApplication([])
    ui = OfficeDialog()
    try:
        ui.mode.setCurrentIndex(ui.mode.findData("demo"))
        ui.fields["output"].setText(str(tmp_path))
        ui.show()
        for i in range(2):
            ui.start.click()
            end = monotonic()+60
            while ui.job and monotonic() < end:
                app.processEvents()
                sleep(.01)
            assert not ui.job and ui.preview.isVisible(), ui.log.toPlainText()
            ui.station.setCurrentIndex(1)
            ui.run_box.setCurrentIndex(2)
            assert len(ui.chart.rows) == 25 and "0.300" in ui.totals.text()
            assert not ui.grab().isNull()
        ui.mode.setCurrentIndex(0)
        assert not ui.preview.isVisible() and not ui.xlsx.isEnabled()
    finally:
        if ui.job:
            ui.job.wait()
        ui.close()
