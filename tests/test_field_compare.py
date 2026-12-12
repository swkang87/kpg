"""같은 처리 조건과 비교 범위를 구분하고 0.10.0 파일 형식도 검증한다."""
from concurrent.futures import CancelledError
import json
from math import hypot, sqrt
import shutil
from threading import Event

import numpy as np
from PIL import Image
import pytest

pytest.importorskip("rasterio")
openpyxl = pytest.importorskip("openpyxl")
from rasterio.transform import from_origin
from conftest import csv_rows
from examples.quality_demo import generate
from kpg import field_compare, quality_pdf
from kpg.config import InputError
from kpg.evidence import verify_result
from kpg.field_tasks import execute
from kpg.report import write_csv
from test_earthwork import dem
from test_terrain import cloud, plane


def compare(a, b):
    return execute("field-compare", a.parent / "실행 비교", inputs=dict(source=a, reference=b), options={})


def table(folder):
    return {row["key"]: row for row in csv_rows(folder / "compare.csv")}


def terrain(tmp_path, **options):
    source = cloud(tmp_path / "합성 지면.las", plane(missing={(3, 3)}))
    return execute("terrain", tmp_path / "지형", inputs=dict(source=source), options=options)


def earth(tmp_path, data, datum="합성 표고", x=100, spacing=1):
    source = dem(tmp_path / "기존.tif", data, transform=from_origin(x, 200, 1, 1))
    reference = dem(tmp_path / "계획.tif", np.zeros((2, 3)), transform=from_origin(x, 200, 1, 1))
    return execute("earthwork", tmp_path / "토공", inputs=dict(source=source, reference=reference),
                   options=dict(datum=datum, spacing=spacing))


def old(folder, command, summary, options):
    data = dict(format="KPG-result-1", version="0.10.0", command=command, summary=summary,
                inputs={}, options=options, utc="2026-12-12T10:00:00+00:00")
    (folder / "task.json").write_text(json.dumps(data), encoding="utf-8")


def test_grid_coverage_workbook_and_preview(tmp_path):
    left, right = terrain(tmp_path), terrain(tmp_path, gap=.6)
    out = compare(left, right)
    s = verify_result(out)["summary"]
    assert s["conditions_changed"] >= 1 and s["command"] == "terrain"
    assert "결측 위치" in s["warnings"][0]
    assert table(out)["dtm_filled_cells"]["delta"] == "1"
    assert table(out)["dtm_nodata_cells"]["delta"] == "-1"
    with Image.open(out / "compare.png") as im:
        assert im.width > 800 and im.height > 800
    assert (out / "compare.csv").read_bytes().startswith(b"\xef\xbb\xbf")
    book = openpyxl.load_workbook(out / "compare.xlsx")
    assert book["요약"]["F3"].value == 1
    assert any(r[0] == "gap" and r[4] == "변경" for r in book["조건"].values)
    book.close()


def test_earth_sign_and_mask_identity(tmp_path):
    a = earth(tmp_path, [[1, 2, 3], [4, -1, np.nan]])
    b = earth(tmp_path, [[1, 4, 3], [4, -2, np.nan]])
    out = compare(a, b)
    assert float(table(out)["cut"]["delta"]) == 2
    assert float(table(out)["fill"]["delta"]) == 1
    assert float(table(out)["net"]["delta"]) == 1
    for move, x in [([[1, 4, 3], [4, np.nan, -2]], 100), ([[1, 4, 3], [4, -2, np.nan]], 101)]:
        changed = earth(tmp_path, move, x=x)
        out = compare(a, changed)
        assert table(out)["cut"]["delta"] == table(out)["section_cut"]["delta"] == ""
        assert table(out)["cut"]["reason"]
    different_spacing = earth(tmp_path, [[1, 4, 3], [4, -2, np.nan]], spacing=.5)
    rows = table(compare(a, different_spacing))
    assert float(rows["cut"]["delta"]) == 2 and not rows["section_cut"]["delta"]


def test_datum_mixed_jobs_same_folder_cancel_and_corruption(tmp_path):
    a = earth(tmp_path, np.ones((2, 3)))
    b = earth(tmp_path, np.ones((2, 3)), datum="다른 기준")
    with pytest.raises(InputError, match="표고 기준"):
        compare(a, b)
    with pytest.raises(InputError, match="같은 작업"):
        compare(a, terrain(tmp_path))
    with pytest.raises(InputError, match="서로 다른"):
        compare(a, a)
    out = tmp_path / "결과"
    out.mkdir()
    cancel = Event()
    cancel.set()
    with pytest.raises(CancelledError):
        field_compare.build(a, out, reference=b, cancel=cancel)
    (b / "difference.tif").write_bytes(b"invalid")
    with pytest.raises(InputError):
        compare(a, b)
    (a / "task.json").unlink()
    with pytest.raises((InputError, FileNotFoundError)):
        compare(a, b)
    assert not list((tmp_path / "토공/실행 비교").iterdir())


def test_same_quality_report_new_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(quality_pdf, "publish", lambda *args: None)
    demo = generate(tmp_path / "품질 합성")
    inputs = dict(source=demo / "report", project=demo / "project")
    a, b = [execute("quality-report", tmp_path / "품질", inputs=inputs, options=dict(vertical=v)) for v in (.1, .15)]
    out = compare(a, b)
    stats = verify_result(out)["summary"]
    assert stats["common_points"] == 4 and stats["synthetic"]
    rows = csv_rows(out / "compare_points.csv")
    assert len(rows) == 16 and all(r["role"] == "검사점" for r in rows)
    assert table(out)["exceeded"]["reason"] and not table(out)["exceeded"]["delta"]
    old_record = verify_result(b)
    s = old_record["summary"]
    s["files"]["gcp_list.txt"] = "f"*64
    old(b, "quality-report", s, old_record["options"])
    out = compare(a, b)
    assert not table(out)["rmse_h_m"]["delta"]
    assert all(not row["delta"] for row in csv_rows(out / "compare_points.csv"))
    points = csv_rows(b / "quality_points.csv")
    points[-1]["role"] = "gcp"
    write_csv(b / "quality_points.csv", tuple(points[0]), points)
    with pytest.raises(InputError, match="역할"):
        compare(a, b)


def cad(path, values, *, datum="기준점 1", east=1, crs="EPSG:5187"):
    path.mkdir()
    valid = [v for v in values if v is not None]
    stats = dict(crs=crs, vertical_reference=datum, sections={"stations_m": [1, 2]}, drawing={},
                 stations=1, drawn=1, measured=len(values), compared=len(valid), missing=len(values)-len(valid),
                 rmse_m=hypot(*valid)/sqrt(len(valid)), warnings=0, exceeded=None)
    old(path, "cad-sheets", stats, dict(tolerance=None, interval=None, band=None, scale=None, per_sheet=None))
    rows = [dict(point=f"=점{i}", station="No.1", easting_m=east if i == 0 else 3, northing_m=2,
                 measured_h_m=10, dh_m=v, cloud_h_m=10+v if v is not None else None) for i, v in enumerate(values)]
    for name in ("height_review", "measured_compare"):
        write_csv(path / (name + ".csv"), tuple(rows[0]), rows)
    return path


def test_measured_union_exact_coordinates_missing_and_excel_safe(tmp_path):
    a = cad(tmp_path / "기준", [.1, .2, .3])
    b = cad(tmp_path / "변경", [.3, -.2, None, .5], east=1.1)
    out = compare(a, b)
    s = verify_result(out)["summary"]
    assert s["common_points"] == 1 and s["missing_points"] == 3
    assert not table(out)["rmse_m"]["delta"]
    rows = csv_rows(out / "compare_points.csv")
    assert "좌표" in rows[0]["reason"] and rows[0]["delta"] == ""
    assert float(rows[1]["delta"]) == pytest.approx(-.4)
    assert rows[2]["reason"] == "실측 편차 미산정" and rows[3]["reason"] == "기준에 없음"
    assert rows[0]["point"].startswith("'=")
    book = openpyxl.load_workbook(out / "compare.xlsx")
    assert book["점별 대조"]["A2"].data_type == "s"
    book.close()


@pytest.mark.parametrize("datum", [None, "미지정", "다른 높이"])
def test_no_cad_height_delta_without_confirmed_match(tmp_path, datum):
    a = cad(tmp_path / "기준", [.1, -.1])
    b = cad(tmp_path / "변경", [.2, .1], datum=datum)
    out = compare(a, b)
    assert not table(out)["rmse_m"]["delta"]
    assert all(not r["delta"] for r in csv_rows(out / "compare_points.csv"))


def test_crs_and_duplicate_names(tmp_path):
    a = cad(tmp_path / "기준", [.1])
    b = cad(tmp_path / "변경", [.2], crs="EPSG:5186")
    with pytest.raises(InputError, match="좌표계"):
        compare(a, b)
    c = shutil.copytree(a, tmp_path / "새 결과")
    rows = csv_rows(c / "measured_compare.csv")
    write_csv(c / "measured_compare.csv", tuple(rows[0]), rows * 2)
    with pytest.raises(InputError, match="중복"):
        compare(a, c)
