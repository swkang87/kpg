"""합성 지형에서 표고 미분과 유로·함몰을 각각 별도 방법으로 검산한다."""
from concurrent.futures import CancelledError
import csv
import json
from math import atan, degrees, hypot, sqrt
from threading import Event

import numpy as np
from PIL import Image
import pytest

rasterio = pytest.importorskip("rasterio")
ndi = pytest.importorskip("scipy.ndimage")

from kpg import landform as lf, landform_maps
from kpg.config import InputError
from kpg.report import sha256


def dem(tmp, z, *, crs="EPSG:5187", dx=2, dy=3, transform=None, unit="m", nodata=np.nan):
    path = tmp / "합성 원본 지형.tif"
    transform = transform or rasterio.transform.from_origin(200, 400, dx, dy)
    with rasterio.open(path, "w", driver="GTiff", width=z.shape[1], height=z.shape[0],
                       count=1, crs=crs, transform=transform, nodata=nodata, dtype="float64") as ds:
        ds.write(np.asarray(z, dtype=float), 1)
        ds.set_band_unit(1, unit)
    return path


def output(tmp):
    folder = tmp / "지형 분석"
    folder.mkdir()
    return folder


def grid(folder, name):
    with rasterio.open(folder / (name+".tif")) as src:
        return src.read(1)


def directions(z, dx=1., dy=1.):
    return lf._direction(np.pad(z, 1, constant_values=np.nan), dx, dy)


def test_end_to_end_across_tile_edges_and_rectangular_resolution(tmp_path):
    rows, cols = 267, 269
    z = np.broadcast_to(800.-2*np.arange(cols), (rows, cols))
    source, folder = dem(tmp_path, z), output(tmp_path)
    before = sha256(source)
    stats = lf.build(source, folder, azimuth=90, altitude=45)
    assert sha256(source) == before
    json.dumps(stats, ensure_ascii=False, allow_nan=False)
    assert stats["valid_cells"] == stats["slope_cells"] == rows*cols
    assert stats["slope_mean_deg"] == stats["slope_max_deg"] == 45
    assert stats["valid_area_m2"] == rows*cols*6
    assert stats["max_flow_area_m2"] == cols*6 and stats["stop_cells"] == rows
    assert stats["depression_volume_m3"] == stats["max_depth_m"] == 0
    assert stats["preview"] == "landform.png"
    for name in ("slope", "aspect", "hillshade", "flow_direction", "flow_area", "depression"):
        with rasterio.open(folder / (name+".tif")) as ds:
            assert ds.crs.to_epsg() == 5187 and ds.shape == (rows, cols)
            assert ds.transform == rasterio.transform.from_origin(200, 400, 2, 3)
            assert ds.count == 1 and ds.units[0] == lf.BANDS[name][0]
            if name == "flow_direction":
                assert ds.nodata == 255 and ds.dtypes == ("uint8",)
                assert "128 NE" in ds.tags()["d8_codes"]
            else:
                assert np.isnan(ds.nodata)
        with Image.open(folder / (name+".png")) as img:
            assert img.size == (1280, 1000)
            img.verify()
    with Image.open(folder / stats["preview"]) as img:
        assert img.size == (1696, 2210)
        img.verify()
    np.testing.assert_allclose(grid(folder, "slope"), 45)
    np.testing.assert_allclose(grid(folder, "aspect"), 90)
    np.testing.assert_allclose(grid(folder, "hillshade"), 255)
    expected = np.ones(z.shape, dtype=np.uint8)
    expected[:, -1] = 0
    np.testing.assert_equal(grid(folder, "flow_direction"), expected)
    np.testing.assert_equal(grid(folder, "flow_area"), np.broadcast_to((np.arange(cols)+1)*6, z.shape))
    np.testing.assert_equal(grid(folder, "depression"), np.zeros_like(z))
    path = folder / "summary.csv"
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    with path.open(encoding="utf-8-sig") as stream:
        table = {row["key"]: row["value"] for row in csv.DictReader(stream)}
    assert float(table["max_flow_area_m2"]) == cols*6
    assert float(table["depression_area_m2"]) == 0.
    assert "255 결측" in table["d8"]


@pytest.mark.parametrize("east,south,bearing", [(-1., 0., 90), (0., 1., 0), (1., 0., 270),
                                                (0., -1., 180), (1., -1., 225), (-1., 1., 45)])
def test_aspect_clockwise_from_north_and_light(east, south, bearing):
    r, c = np.mgrid[0:5, 0:8]
    z = c*east*2 + r*south*3
    slope, aspect, shade = lf._relief(np.pad(z, 1, constant_values=np.nan), 2, 3, lf._light(bearing, 0))
    g = hypot(east, south)
    np.testing.assert_allclose(slope, degrees(atan(g)))
    np.testing.assert_allclose(aspect, bearing)
    np.testing.assert_allclose(shade, 255*g/sqrt(1+g*g))
    _, _, dark = lf._relief(np.pad(z, 1, constant_values=np.nan), 2, 3, lf._light(bearing+180, 0))
    np.testing.assert_equal(dark, 0.)


def test_no_interpolation_through_holes_and_no_direction_on_flat():
    z = np.full((5, 6), 7.)
    z[2, 1] = z[2, 3] = np.nan
    slope, aspect, shade = lf._relief(np.pad(z, 1, constant_values=np.nan), 2, 3, lf._light(315, 30))
    assert np.isnan(slope[2, 2]) and np.isnan(shade[2, 2])  # 동·서 이웃 모두 없음
    assert np.isnan(slope[2, 0])  # 바깥과 결측 사이 고립 칸
    assert slope[2, 4] == 0 and np.isnan(aspect).all()
    assert np.isnan(slope[2, 3]) and np.isnan(shade[2, 3])
    assert shade[0, 0] == pytest.approx(127.5)
    d = directions(z)
    assert (d[~np.isfinite(z)] == 255).all() and (d[np.isfinite(z)] == 0).all()
    np.testing.assert_equal(lf._accumulate(d), np.isfinite(z).astype(int))


def test_steepest_drop_over_distance_and_ties():
    z = np.full((3, 3), 10.)
    z[1, 2] = 7
    z[2, 1] = 8
    z[2, 2] = 6
    assert directions(z)[1, 1] == 1   # 대각선 낙차 4보다 동쪽 기울기 3이 더 크다.
    assert directions(z, dx=3, dy=1)[1, 1] == 4
    z[2, 1] = 7
    assert directions(z)[1, 1] == 1
    z[2, 2] = 4
    assert directions(z)[1, 1] == 2


def test_pit_minimax_spill_diagonal_and_nodata_boundary(tmp_path):
    z = np.full((7, 7), 15.)
    z[0, 0], z[1, 1], z[2, 2], z[3, 3], z[3, 4] = 9, 11, 10, 2, 1
    z[6, 0] = -9999
    path = dem(tmp_path, z, nodata=-9999)
    folder = output(tmp_path)
    summary = lf.build(path, folder)
    depth = grid(folder, "depression")
    assert depth[3, 4] == 10 and depth[3, 3] == 9 and depth[2, 2] == 1
    assert depth[0, 0] == 0 and np.isnan(depth[6, 0])
    assert summary["depression_area_m2"] == 18 and summary["depression_volume_m3"] == 120
    assert summary["missing_cells"] == 1 and summary["valid_cells"] == 48
    assert summary["max_depth_m"] == 10
    assert grid(folder, "flow_direction")[6, 0] == 255
    assert np.isnan(grid(folder, "flow_area")[6, 0])
    # 원지형의 배수 방향은 저지대를 채워 만든 표면과 다르다.
    assert grid(folder, "flow_direction")[3, 3] == 1
    z[2, 2] = z[6, 0] = np.nan
    depth = lf._depression(z, directions(z))
    assert depth[3, 3] == 0 and depth[3, 4] == 1 and np.isnan(depth[2, 2])


def test_singleton_is_valid_but_no_gradient(tmp_path, monkeypatch):
    monkeypatch.setattr(landform_maps, "report", lambda *args: None)
    path = dem(tmp_path, np.zeros((1, 1)))
    folder = output(tmp_path)
    stats = lf.build(path, folder)
    json.dumps(stats, allow_nan=False)
    assert stats["slope_mean_deg"] is None and stats["aspect_cells"] == stats["slope_cells"] == 0
    assert np.isnan(grid(folder, "hillshade")[0, 0])
    assert grid(folder, "flow_area")[0, 0] == 6 and grid(folder, "depression")[0, 0] == 0


def test_random_drainage_matches_cell_walk_and_flood_by_each_elevation():
    rng = np.random.default_rng(735)
    for _ in range(36):
        z = rng.integers(-5, 10, (11, 14)).astype(float)
        z[rng.random(z.shape) < .07] = np.nan
        valid = np.isfinite(z)
        d8 = directions(z, 1.5, .5)
        # 검산은 모든 시작점에서 직접 최종 정지점까지 따라간다.
        brute = np.zeros(z.shape, dtype=int)
        for r, c in zip(*np.nonzero(valid)):
            brute[r, c] += 1
            while d8[r, c]:
                dr, dc = lf.D8[int(d8[r, c]).bit_length()-1]
                assert z[r+dr, c+dc] < z[r, c]
                r, c = r+dr, c+dc
                brute[r, c] += 1
        np.testing.assert_equal(lf._accumulate(d8), brute)
        # 낮은 수위부터 경계와 연결된 칸만 채워 최초 연결 수위를 별도로 찾는다.
        square = np.ones((3, 3), bool)
        exits = valid & ~ndi.binary_erosion(valid, square)
        depth = np.full_like(z, np.nan)
        for level in np.unique(z[valid]):
            reached = ndi.binary_propagation(exits & (z<=level), square, mask=z<=level)
            first = reached & ~np.isfinite(depth)
            depth[first] = level-z[first]
        np.testing.assert_equal(lf._depression(z, d8), depth)


@pytest.mark.parametrize("options", [
    dict(altitude=91), dict(altitude=-1.), dict(altitude=float("nan")),
    dict(azimuth=361.), dict(azimuth=True), dict(azimuth="0"),
])
def test_bad_sun_stops_before_writing(tmp_path, options):
    source = dem(tmp_path, np.ones((4, 4)))
    folder = output(tmp_path)
    with pytest.raises(InputError):
        lf.build(source, folder, **options)
    assert not any(folder.iterdir())


@pytest.mark.parametrize("options", [
    dict(crs=None), dict(crs="EPSG:4326"), dict(unit="ft"),
    dict(transform=rasterio.Affine(1., .5, 0., 0., -1., 1.)),
])
def test_unusable_source_rejected(tmp_path, options):
    source = dem(tmp_path, np.ones((4, 4)), **options)
    with pytest.raises(InputError):
        lf.build(source, output(tmp_path))


def test_no_overwrite_and_cancellation(tmp_path):
    source = dem(tmp_path, np.ones((5, 5)))
    with pytest.raises(InputError, match="빈 폴더"):
        lf.build(source, tmp_path)
    cancel = Event()
    cancel.set()
    with pytest.raises(CancelledError):
        lf.build(source, output(tmp_path), cancel=cancel)
    with pytest.raises(CancelledError):
        lf._accumulate(np.zeros((8, 8), dtype=np.uint8), cancel)
    with pytest.raises(CancelledError):
        lf._depression(np.ones((6, 6)), np.zeros((6, 6)), cancel)


def test_source_rechecked_after_mapping(tmp_path, monkeypatch):
    path = dem(tmp_path, np.ones((5, 5)))
    monkeypatch.setattr(landform_maps, "report", lambda *args: path.write_bytes(b"modified"))
    with pytest.raises(InputError, match="변경"):
        lf.build(path, output(tmp_path))
