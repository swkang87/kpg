"""검산할 수 있는 합성 격자로 부호, 계산 면적, 단면 위치와 결측 처리를 확인한다."""
from concurrent.futures import CancelledError
import csv
import json
from threading import Event

import numpy as np
from PIL import Image
from pyproj import CRS
import pytest

openpyxl = pytest.importorskip("openpyxl")
rasterio = pytest.importorskip("rasterio")
from rasterio.transform import Affine, from_origin

from kpg import earthwork
from kpg.config import InputError
from kpg.report import sha256


def dem(path, data, *, transform=from_origin(100, 200, 1, 1), crs="EPSG:5187", unit="m",
        count=1, nodata=np.nan, mask=None, scale=1., offset=0., **tags):
    a = np.array(data, dtype=float)
    with rasterio.open(path, "w", driver="GTiff", count=count, width=a.shape[1], height=a.shape[0],
                       dtype="float64", nodata=nodata, transform=transform, crs=crs) as ds:
        ds.write(a, 1)
        ds.scales, ds.offsets = [scale] * count, [offset] * count
        if mask is not None:
            ds.write_mask(np.array(mask, dtype=bool))
        if unit:
            ds.set_band_unit(1, unit)
        ds.update_tags(**tags)
    return path


def run(a, b, *, name="토공 결과", datum="합성 기준", **options):
    out = a.parent / name
    out.mkdir()
    stats = earthwork.build(a, out, reference=b, datum=datum, **options)
    json.dumps(stats, allow_nan=False)
    return stats, out


def table(out, name):
    path = out / (name + ".csv")
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def test_offset_overlap_sign_units_masks_and_workbook(tmp_path):
    a = dem(tmp_path / "기존 지형.tif", [[99, 99, 99, 99], [99, 8, 4, 6], [99, 6, 4, 8]],
            scale=.5, offset=1, gap_m=.5, interpolated_cells=3, vertical_datum="합성 기준")
    b = dem(tmp_path / "계획안.tif", [[3, 4, 4, 55], [-9999, 6, 7, 55], [55] * 4],
            nodata=-9999, transform=from_origin(101, 199, 1, 1), mask=[[1, 1, 1, 1], [1, 0, 1, 1], [1] * 4])
    digests = sha256(a), sha256(b)
    s, out = run(a, b)
    assert (sha256(a), sha256(b)) == digests
    assert (s["area"], s["covered_area"], s["coverage"]) == (6, 4, 4 / 6)
    assert s["source_area"] == s["reference_area"] == 12
    assert (s["missing_cells"], s["source_missing"], s["reference_missing"]) == (2, 0, 2)
    assert (s["cut"], s["fill"], s["net"]) == (2., 3., -1.)
    assert (s["comparable_area"], s["comparable_cut"], s["comparable_fill"]) == (3, 2., 1.)
    assert (s["section_cut"], s["section_fill"], s["delta_net"]) == (3., 0., 2.)
    with rasterio.open(out / "difference.tif") as ds:
        assert ds.crs.to_epsg() == 5187 and ds.transform == from_origin(101, 199, 1, 1)
        assert ds.units == ("m",) and ds.tags()["vertical_datum"] == "합성 기준"
        assert np.isnan(ds.nodata) and ds.dtypes == ("float64",)
        np.testing.assert_equal(ds.read(1), [[2, -1, 0], [np.nan, np.nan, -2]])
    with Image.open(out / "difference.png") as image:
        assert image.mode == "RGBA" and image.size == (3, 2)
        red, blue, zero = np.array(image)[0]
        assert red[0] > red[2] and blue[0] < blue[2] and zero[0] == zero[2]
        assert zero[3] == 255 and image.getpixel((0, 1))[3] == 0
    summary = {r["key"]: r["value"] for r in table(out, "summary")}
    assert summary["source_interpolated_cells"] == "3" and summary["datum"] == "합성 기준"
    assert s["partial_overlap"] and summary["overlap_status"].startswith("부분 겹침")
    assert summary["comparison_status"] == "유효 면적 일부"
    assert float(summary["net"]) == -1
    wb = openpyxl.load_workbook(out / "earthwork.xlsx")
    assert wb.sheetnames == ["요약", "구간별 토공량", "측점별 단면"]
    sheet = wb["구간별 토공량"]
    assert sheet["F2"].value == 2 and sheet["G2"].value == 3 and sheet["Q2"].value == 3
    assert sheet["W2"].value == "=C2*(M2+N2)/2-Q2" and sheet["X2"].value == "=C2*(O2+P2)/2-R2"
    assert wb["측점별 단면"]["B2"].value == 101
    wb.close()


@pytest.mark.parametrize("axis", ["x", "y"])
def test_rectangular_cells_station_direction_and_short_last_interval(tmp_path, axis):
    # 진행 방향 2 m, 횡방향 3 m. 높이차 2, -2, 4 m. 2.5 m의 단면은 -1 m이다.
    data, t = ([[2, -2, 4]], from_origin(10, 26, 2, 3)) if axis == "x" else (
        [[4], [-2], [2]], from_origin(10, 26, 3, 2))
    a = dem(tmp_path / "before.tif", data, transform=t)
    b = dem(tmp_path / "after.tif", np.zeros_like(data), transform=t)
    stats, out = run(a, b, axis=axis, spacing=2.5)
    assert (stats["cut"], stats["fill"], stats["net"]) == (36, 12, 24)
    assert stats["area"] == stats["comparable_area"] == stats["covered_area"] == 18
    rows = table(out, "intervals")
    assert [float(r["length_m"]) for r in rows] == [2.5, 2.5, 1]
    assert [float(r["cut_m3"]) for r in rows] == [12, 12, 12]
    assert [float(r["fill_m3"]) for r in rows] == [3, 9, 0]
    assert [float(r["section_cut_m3"]) for r in rows] == [7.5, 15, 12]
    assert [float(r["section_fill_m3"]) for r in rows] == [3.75, 3.75, 0]
    assert (stats["section_cut"], stats["section_fill"], stats["section_net"]) == (34.5, 7.5, 27)
    assert (stats["delta_cut"], stats["delta_fill"], stats["delta_net"]) == (-1.5, -4.5, 3)
    stations = table(out, "sections")
    origin = 10 if axis == "x" else 20
    assert [float(r["coordinate_m"]) - origin for r in stations] == [0, 2.5, 5, 6]
    assert [float(r["cut_m2"]) for r in stations] == [6, 0, 12, 12]
    assert [float(r["fill_m2"]) for r in stations] == [0, 3, 0, 0]


def test_no_interpolation_across_hole_or_missing_section(tmp_path):
    a = dem(tmp_path / "a.tif", [[4, np.nan, 2], [6, np.nan, -1]])
    b = dem(tmp_path / "b.tif", [[0, 0, 0], [0, np.nan, 0]])
    s, out = run(a, b, spacing=3)
    assert (s["cut"], s["fill"], s["valid_cells"], s["missing_cells"]) == (12, 1, 4, 2)
    assert (s["source_missing"], s["reference_missing"], s["comparable_area"]) == (2, 1, 0)
    assert s["section_cut"] is s["comparable_fill"] is s["delta_net"] is None
    assert {r["key"]: r["value"] for r in table(out, "summary")}["comparison_status"] == "비교 불가"
    assert table(out, "intervals")[0]["section_cut_m3"] == ""
    assert [float(r["valid_width_m"]) for r in table(out, "sections")] == [2, 2]
    s, out = run(a, b, name="반 칸", spacing=.5)
    rows = table(out, "intervals")
    assert rows[0]["section_cut_m3"] == "5.0" and rows[1]["section_cut_m3"] == ""
    assert rows[2]["valid_m2"] == "0.0" and rows[2]["cut_m3"] == rows[2]["net_m3"] == ""
    assert table(out, "sections")[3]["fill_m2"] == ""
    assert s["comparable_intervals"] == 2 and s["comparable_area"] == 2
    assert (s["section_cut"], s["section_fill"]) == (6, .5)


def test_zero_difference_subcell_rounding_and_safe_text(tmp_path):
    a = dem(tmp_path / "=1+2.tif", [[1, 2, 3]], unit=None, transform=from_origin(100, 200, .1, .1))
    s, out = run(a, a, spacing=.03, datum="+합성")
    assert s["intervals"] == 10 and s["cut"] == s["section_fill"] == s["delta_net"] == 0
    assert s["covered_area"] == pytest.approx(.03) and s["comparable_area"] == pytest.approx(.03)
    assert len(table(out, "sections")) == 11
    summary = {r["key"]: r["value"] for r in table(out, "summary")}
    assert summary["source"] == "'=1+2.tif" and summary["datum"] == "'+합성"
    wb = openpyxl.load_workbook(out / "earthwork.xlsx")
    assert wb["요약"]["B2"].data_type == "s"
    wb.close()


@pytest.mark.parametrize("options,reason", [
    ({"crs": None}, "좌표계"), ({"crs": "EPSG:4326"}, "투영"), ({"crs": "EPSG:2277"}, "미터"),
    ({"crs": "EPSG:5186"}, "좌표계"), ({"unit": "ft"}, "미터"), ({"count": 2}, "단일"),
    ({"vertical_datum": "다른 기준"}, "표고 기준"), ({"scale": 0}, "배율"),
    ({"transform": from_origin(100, 200, .5, 1)}, "해상도"),
    ({"transform": from_origin(100.5, 200, 1, 1)}, "정렬"),
    ({"transform": from_origin(100, 200.5, 1, 1)}, "정렬"),
    ({"transform": from_origin(102, 200, 1, 1)}, "겹치지"),
    ({"transform": from_origin(100, 200, 1, -1)}, "북쪽"),
    ({"transform": Affine(1, .1, 100, 0, -1, 200)}, "회전"),
])
def test_unsafe_rasters_rejected(tmp_path, options, reason):
    a = dem(tmp_path / "a.tif", [[0, 0]])
    b = dem(tmp_path / "b.tif", [[1, 2]], **options)
    with pytest.raises(InputError, match=reason):
        run(a, b)


def test_different_compound_vertical_crs(tmp_path):
    a = dem(tmp_path / "a.tif", [[0]], crs=CRS("EPSG:32652+5773"))
    b = dem(tmp_path / "b.tif", [[1]], crs=CRS("EPSG:32652+3855"))
    with pytest.raises(InputError, match="표고 기준"):
        run(a, b)


@pytest.mark.parametrize("options", [
    {"datum": "  "}, {"datum": "미확인"}, {"axis": "z"}, {"spacing": 0}, {"spacing": True},
    {"spacing": float("nan")}, {"spacing": float("inf")}, {"spacing": .000001},
])
def test_input_checks(tmp_path, options):
    a = dem(tmp_path / "a.tif", [[1]])
    with pytest.raises(InputError):
        run(a, a, **options)


def test_no_shared_cells_cancellation_and_no_overwrite(tmp_path):
    a = dem(tmp_path / "a.tif", [[1, np.nan]])
    b = dem(tmp_path / "b.tif", [[np.nan, 2]])
    with pytest.raises(InputError, match="유효한 칸"):
        run(a, b)
    stop = Event()
    stop.set()
    with pytest.raises(CancelledError):
        run(a, a, name="취소", cancel=stop)
    assert not any((tmp_path / "취소").iterdir())
    digest = sha256(a)
    with pytest.raises(InputError, match="빈 폴더"):
        earthwork.build(a, tmp_path, reference=a, datum="합성 기준")
    assert sha256(a) == digest


def test_changed_reference_is_not_accepted(tmp_path, monkeypatch):
    a = dem(tmp_path / "a.tif", [[1, 2]])
    b = dem(tmp_path / "b.tif", [[1, 2]])
    monkeypatch.setattr(earthwork, "report", lambda *args: b.write_bytes(b"changed"))
    with pytest.raises(InputError, match="변경"):
        run(a, b)


def test_multi_tile_grid_with_unequal_extents_and_partial_last_interval(tmp_path):
    rng = np.random.default_rng(17)
    values = rng.normal(size=(1013, 1003))
    values[10::100, 20::100] = np.nan
    a = dem(tmp_path / "a.tif", values, transform=from_origin(500000.2, 2000000.3, .1, .1))
    b = dem(tmp_path / "b.tif", np.zeros_like(values), transform=from_origin(500000.1, 2000000.4, .1, .1))
    expected = values[:-1, :-1]
    for axis in ("x", "y"):
        s, out = run(a, b, name=axis, axis=axis, spacing=1.63)
        assert s["covered_area"] == pytest.approx(np.isfinite(expected).sum() * .01)
        assert s["cut"] == pytest.approx(np.nansum(np.maximum(expected, 0)) * .01)
        assert s["fill"] == pytest.approx(np.nansum(np.maximum(-expected, 0)) * .01)
        assert s["comparable_area"] < s["covered_area"] < s["area"]
        with rasterio.open(out / "difference.tif") as ds:
            np.testing.assert_equal(ds.read(1), expected)


def test_terrain_products_match_known_uniform_lowering(tmp_path):
    pytest.importorskip("contourpy")
    pytest.importorskip("scipy")
    import laspy
    from kpg import terrain

    paths = []
    for name, z in (("기존", 10.), ("완료", 8.)):
        h = laspy.LasHeader(point_format=7, version="1.4")
        h.add_crs(CRS.from_epsg(5187))
        cloud = laspy.LasData(h)
        cloud.x, cloud.y = np.tile([100., 100.5, 101.], 2), np.repeat([200., 200.5], 3)
        cloud.z, cloud.classification = np.full(6, z), np.full(6, 2, dtype=np.uint8)
        source, folder = tmp_path / f"{name}.las", tmp_path / name
        cloud.write(source)
        folder.mkdir()
        terrain.build(source, folder)
        paths.append(folder / "dtm.tif")
    s, out = run(*paths)
    assert s["covered_area"] == 1.5 and s["cut"] == s["section_cut"] == 3.
    assert s["fill"] == s["section_fill"] == 0.
    summary = {r["key"]: r["value"] for r in table(out, "summary")}
    assert summary["source_interpolated_cells"] == summary["reference_interpolated_cells"] == "0"
