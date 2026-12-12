"""시기 전체의 공통 영역, 변화 방향과 기간별 회복을 독립 검산한다."""
from concurrent.futures import CancelledError
import csv
from threading import Event

import numpy as np
import pytest

pytest.importorskip("scipy")
openpyxl = pytest.importorskip("openpyxl")
rio = pytest.importorskip("rasterio")
from rasterio.transform import from_origin
from PIL import Image
from kpg import delivery, elevation_change as change
from kpg.config import InputError
from kpg.evidence import verify_result
from kpg.field_tasks import execute, read_preset
from test_earthwork import dem

TWO = "2024-02-28,2024-03-01"
THREE = "2024-02-28, 2024-02-29, 2024-03-01"


def run(a, b, *, mid=None, dates=TWO, **options):
    out = a.parent / "검토"
    return execute("elevation-change", out, inputs=dict(source=a, reference=b, middle=mid),
                   options=dict(datum="공통", dates=dates, **options))


def test_two_dates_signed_zones_min_area_and_delivery(tmp_path):
    a = dem(tmp_path/"기준.tif", np.ones((3, 4)) * 20, scale=.5)
    b = dem(tmp_path/"마지막.tif", [[8, 10, 10, 11], [10, 9, 12, 10], [11, 10.25, 10, np.nan]])
    path = run(a, b, threshold=.25, min_area=2.)
    record = verify_result(path)["summary"]
    p, = record["periods"]
    assert record["zones"] == 2
    assert p["days"] == 2 and p["area_m2"] == 11
    assert [p[k] for k in ("cut_m3", "fill_m3", "net_m3", "up_m3", "down_m3")] == [3, 4.25, 1.25, 4, 3]
    assert p["within_m2"] == 6 and p["min_m"] == -2 and p["max_m"] == 2
    assert read_preset("elevation-change", path / "settings.json") == dict(threshold=.25, min_area=2.)
    with rio.open(path/"zones.tif") as src:
        np.testing.assert_equal(src.read(1), [[1, 0, 0, 2], [0, 1, 2, 0], [0, 0, 0, -1]])
        assert src.nodata == -1 and src.tags()["earlier"] == "2024-02-28"
    with (path/"zones.csv").open(encoding="utf-8-sig") as f:
        down, up = csv.DictReader(f)
    assert float(down["peak_e"]) == 100.5 and float(down["peak_n"]) == 199.5
    assert float(up["peak_m"]) == 2 and float(up["volume_m3"]) == 3
    Image.open(path/"change.png").verify()
    book = openpyxl.load_workbook(path/"changes.xlsx", read_only=True)
    assert book["기간별 변화"].max_row == 2 and book["검토 구역"].max_row == 3
    book.close()
    assert len(delivery.plan([path])) == 4
    assert len(delivery.plan([path], include_data=True)) == 6


def test_three_dates_common_extent_no_false_net(tmp_path):
    a = dem(tmp_path/"A.tif", np.full((3, 5), 10.), transform=from_origin(96, 200, 2, 1))
    b = dem(tmp_path/"B.tif", [[11, 9, np.nan], [10, 11, 10]], transform=from_origin(100, 199, 2, 1))
    c = dem(tmp_path/"C.tif", np.full((2, 5), 10.), transform=from_origin(98, 199, 2, 1))
    path = run(a, c, mid=b, dates=THREE)
    stats = verify_result(path)["summary"]
    assert stats["partial_overlap"] and stats["valid_cells"] == 5 and stats["zones"] == 0
    x, y, total = stats["periods"]
    assert x["cut_m3"] == y["fill_m3"] == 2 and x["fill_m3"] == y["cut_m3"] == 4
    assert total["net_m3"] == total["cut_m3"] == 0 and total["area_m2"] == 10
    assert total["net_m3"] == x["net_m3"] + y["net_m3"]
    for name in ("first_middle", "middle_last", "change"):
        with rio.open(path/(name+".tif")) as ds:
            assert ds.shape == (2, 3) and ds.bounds.left == 100 and ds.bounds.top == 199
            assert np.isnan(ds.read(1)[0, 2])
    assert len(delivery.plan([path], include_data=True)) == 8


@pytest.mark.parametrize("dates", ["", "a,b", "2024-02-29", "2024-02-28,2024-02-28",
                                   "2025-02-29,2025-03-01", "2025-04-01,2025-03-31", THREE, "20250201,20250301"])
def test_date_order_and_format(dates):
    with pytest.raises(InputError):
        change._dates(dates, 2)


@pytest.mark.parametrize("bad", ["same", "unit", "datum", "shift", "empty", "crs", "separate"])
def test_reject_mismatched_grids(tmp_path, bad):
    a = dem(tmp_path/"A.tif", [[1, 2]])
    kwargs = {"unit": dict(unit="ft"), "shift": dict(transform=from_origin(100.5, 200, 1, 1)),
              "datum": dict(vertical_datum="별도"), "crs": dict(crs="EPSG:5186"),
              "separate": dict(transform=from_origin(110, 200, 1, 1))}
    b = dem(tmp_path/"B.tif", [[np.nan, np.nan]] if bad == "empty" else [[1, 2]], **kwargs.get(bad, {}))
    with pytest.raises(InputError):
        run(a, a if bad == "same" else b)
    assert not list((tmp_path/"검토").iterdir())


def test_cancel_change_and_preserve_inputs(tmp_path, monkeypatch):
    a = dem(tmp_path/"A.tif", [[1., 2.]])
    b = dem(tmp_path/"B.tif", [[2., 1.]])
    event = Event()
    event.set()
    with pytest.raises(CancelledError):
        change.build(a, tmp_path, reference=b, dates=TWO, datum="공통", cancel=event)
    # 일부 파일시스템에서는 touch의 시각 정밀도가 낮으므로 길이도 달라지게 한다.
    monkeypatch.setattr(change, "publish", lambda *args: a.write_bytes(b"changed"))
    with pytest.raises(InputError, match="변경"):
        run(a, b)
    assert not list((tmp_path/"검토").iterdir())


@pytest.mark.parametrize("offset", [0., -100., -1000.])
def test_scaled_decimal_limit_is_not_exceeded(tmp_path, offset):
    values = np.arange(10, 16).reshape(2, 3) - offset*10
    a = dem(tmp_path/"A.tif", values, scale=.1, offset=offset)
    b = dem(tmp_path/"B.tif", values+1, scale=.1, offset=offset)
    stats = verify_result(run(a, b, threshold=.1, min_area=0))["summary"]
    assert stats["zones"] == 0
    assert stats["periods"][0]["up_m2"] == 0
    assert stats["periods"][0]["fill_m3"] == pytest.approx(.6)


def test_minimum_zone_area_is_inclusive(tmp_path):
    t = from_origin(100, 200, .7, .7)
    a = dem(tmp_path/"A.tif", np.zeros((10, 10)), transform=t)
    b = dem(tmp_path/"B.tif", np.ones((10, 10)), transform=t)
    stats = verify_result(run(a, b, min_area=49.))["summary"]
    assert stats["zones"] == 1


def test_direct_build_never_overwrites_input(tmp_path):
    a = dem(tmp_path/"change.tif", [[1., 2.]])
    b = dem(tmp_path/"B.tif", [[2., 1.]])
    original = a.read_bytes()
    with pytest.raises(InputError, match="빈 폴더"):
        change.build(a, tmp_path, reference=b, dates=TWO, datum="공통")
    assert a.read_bytes() == original


@pytest.mark.filterwarnings("ignore::rasterio.errors.NotGeoreferencedWarning")
def test_resume_rechecks_world_file(tmp_path):
    from kpg.batch import validate, read_batch, run_batch
    a = dem(tmp_path/"A.tif", np.ones((3, 4)))
    b = tmp_path/"B.tif"
    with rio.open(b, "w", driver="GTiff", width=4, height=3, count=1, dtype="float64", crs="EPSG:5187") as ds:
        ds.write(np.zeros((3, 4)), 1)
    world = b.with_suffix(".tfw")
    world.write_text("1\n0\n0\n-1\n100.5\n199.5\n")
    jobs = validate([dict(command="elevation-change", name="변화", inputs=dict(source=a, reference=b),
                          options=dict(dates=TWO, datum="공통"))])
    first = run_batch(jobs, tmp_path/"검사")
    assert read_batch(first)["status"] == "completed"
    world.write_text("1\n0\n0\n-1\n101.5\n199.5\n")
    second = run_batch(jobs, tmp_path/"검사", resume=first)
    row, = read_batch(second)["items"]
    assert row["status"] == "success"
    assert verify_result(row["result"])["summary"]["valid_cells"] == 9
