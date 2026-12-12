"""합성 LAS/LAZ의 동일한 지형을 격자, DXF, LandXML로 각각 다시 읽어 확인한다."""
from concurrent.futures import CancelledError
import json
import math
from threading import Event
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import ezdxf
import laspy
import numpy as np
from PIL import Image
from pyproj import CRS
import pytest

pytest.importorskip("scipy")
pytest.importorskip("contourpy")
rasterio = pytest.importorskip("rasterio")

from kpg import terrain
from kpg.config import InputError
from kpg.report import sha256


def cloud(path, rows, epsg=5187):
    h = laspy.LasHeader(point_format=7, version="1.4")
    h.scales = np.full(3, .001)
    if epsg:
        h.add_crs(CRS.from_epsg(epsg))
    las = laspy.LasData(h)
    x, y, z, cls, withheld = np.array(rows).T
    las.x, las.y, las.z = x, y, z
    las.classification = cls.astype(np.uint8)
    las.withheld = withheld.astype(np.uint8)
    las.write(path)
    return path


def plane(n=7, missing=(), z=lambda i, j: 10 + .1 * i + .05 * j):
    return [(200000.25 + .5 * i, 600000.25 + .5 * j, z(i, j), 2, 0)
            for j in range(n) for i in range(n) if (i, j) not in missing]


def run(source, name="새 결과", **kwargs):
    folder = source.parent / name
    folder.mkdir()
    stats = terrain.build(source, folder, **kwargs)
    json.dumps(stats, allow_nan=False)
    return folder, stats


def raster(folder, name):
    with rasterio.open(folder / (name + ".tif")) as ds:
        return ds.read(1)


@pytest.mark.parametrize("suffix", ["LAS", "laz"])
def test_ground_mean_maximum_surface_and_shared_georeference(tmp_path, suffix, monkeypatch):
    rows = plane(4)
    e, n, _, _, _ = rows[0]
    rows.extend([(e, n, 14, 2, 0), (e, n, 40, 6, 0), (e, n, 500, 2, 1)])
    source = cloud(tmp_path / f"합성 원본.{suffix}", rows)
    digest = sha256(source)
    monkeypatch.setattr(terrain, "CHUNK", 3)
    folder, stats = run(source)
    assert sha256(source) == digest
    assert stats["points"] == 19 and stats["ground_points"] == 17 and stats["withheld_points"] == 1
    assert stats["dsm_observed_cells"] == stats["dtm_observed_cells"] == 16
    assert stats["dtm_filled_cells"] == 0 and stats["grid_area_m2"] == stats["dtm_area_m2"] == 4
    assert raster(folder, "dsm")[-1, 0] == 40 and raster(folder, "dtm")[-1, 0] == 12
    for name in ("dsm", "dtm", "slope", "hillshade"):
        with rasterio.open(folder / (name + ".tif")) as ds:
            assert ds.crs.to_epsg() == 5187 and ds.shape == (4, 4)
            assert ds.transform == rasterio.transform.from_origin(200000, 600002, .5, .5)
            assert ds.xy(3, 0) == (e, n) and ds.count == 1 and np.isnan(ds.nodata)
            assert ds.tags()["interpolated_cells"] == "0" and ds.tags()["ground_class"] == "2"
            if name in ("dsm", "dtm"):
                assert ds.units == ("m",)
        with Image.open(folder / (name + ".png")) as image:
            assert image.mode == "RGBA" and image.size == (4, 4)
    assert stats["contours"] == 1


def test_real_slope_hillshade_and_custom_class(tmp_path):
    source = cloud(tmp_path / "경사.las", [(*p[:3], 255, 0) for p in plane(5)])
    folder, stats = run(source, ground_class=255)
    assert stats["ground_class"] == 255
    np.testing.assert_allclose(raster(folder, "slope"), math.degrees(math.atan(math.hypot(.2, .1))), atol=1e-10)
    light = (.5 * (.2 - .1) + math.sqrt(.5)) / math.sqrt(1 + .2**2 + .1**2)
    np.testing.assert_allclose(raster(folder, "hillshade"), 255 * light, atol=1e-10)


def test_origin_aligned_grid_including_negative_and_exact_edge_values(tmp_path):
    for delta in (0, .1):
        rows = [(500000.3 + delta + .1*i, -.3 + .1*j, i + 10*j, 2, 0) for i in range(3) for j in range(3)]
        source = cloud(tmp_path / f"경계{delta}.las", rows, epsg=32652)
        folder, _ = run(source, str(delta), resolution=.1)
        with rasterio.open(folder / "dtm.tif") as ds:
            assert ds.shape == (3, 3)
            np.testing.assert_allclose(ds.transform.c, 500000.3 + delta, rtol=0, atol=1e-9)
            assert ds.transform.f == pytest.approx(0, abs=1e-10)
            np.testing.assert_array_equal(ds.read(1), [[20, 21, 22], [10, 11, 12], [0, 1, 2]])


def test_nodata_separates_tin_faces_and_contours(tmp_path):
    source = cloud(tmp_path / "빈칸.las", plane(missing={(3, 3)}, z=lambda i, j: .5 * i))
    folder, stats = run(source, interval=.25)
    assert stats["dtm_cells"] == 48 and stats["dtm_area_m2"] == 12
    assert stats["tin_faces"] == 64 and stats["tin_area_m2"] == 8
    for name in ("dsm", "dtm", "slope", "hillshade"):
        assert np.isnan(raster(folder, name)[3, 3])
        with Image.open(folder / (name + ".png")) as img:
            assert img.getpixel((3, 3))[-1] == 0
    assert np.isnan(raster(folder, "slope")[3, 4])
    root = ET.parse(folder / "terrain.xml").getroot()
    assert root.tag == "{http://www.landxml.org/schema/LandXML-1.2}LandXML"
    assert root.find("{*}CoordinateSystem").get("epsgCode") == "5187"
    points = {}
    for p in root.findall(".//{*}P"):
        north, east, z = map(float, p.text.split())
        points[int(p.get("id"))] = (east, north, z)
    assert len(points) == stats["tin_points"] == 48 and points[1] == (200000.25, 600003.25, 0)
    faces = root.findall(".//{*}F")
    mesh = ezdxf.readfile(folder / "tin.dxf")
    assert not mesh.audit().errors
    triangles = list(mesh.modelspace().query("3DFACE"))
    assert len(faces) == len(triangles) == 64
    for f, face in zip(faces, triangles):
        vertices = np.array([points[int(i)] for i in f.text.split()])
        np.testing.assert_allclose(vertices, [face.dxf.vtx0, face.dxf.vtx1, face.dxf.vtx2], rtol=0, atol=1e-8)
        assert np.linalg.det(vertices[1:, :2] - vertices[0, :2]) == pytest.approx(.25)
        assert not np.all(np.abs(vertices[:, :2].mean(axis=0) - (200001.75, 600001.75)) < .5)
    contours = ezdxf.readfile(folder / "contours.dxf")
    assert not contours.audit().errors
    assert len(contours.modelspace()) == stats["contours"]
    for poly in contours.modelspace():
        assert poly.is_3d_polyline
        xyz = np.asarray(list(poly.points()))
        np.testing.assert_allclose(xyz[:, 0] - 200000.25, xyz[:, 2])
        midpoints = .5 * (xyz[1:, :2] + xyz[:-1, :2])
        assert not np.any(np.all(np.abs(midpoints - (200001.75, 600001.75)) < .5, axis=1))


@pytest.mark.parametrize("gap,added", [(0, 0), (.49, 0), (.5, 1), (1., 5)])
def test_only_enclosed_whole_holes_with_nearby_observations_are_interpolated(tmp_path, gap, added):
    missing = {(0, 0), (1, 1), (2, 4), (5, 5), (5, 6), (6, 5), (6, 6)}
    source = cloud(tmp_path / "구멍.las", plane(9, missing))
    folder, stats = run(source, gap=gap)
    for name in ("dsm", "dtm"):
        assert stats[name + "_observed_cells"] == 74 and stats[name + "_filled_cells"] == added
        a = raster(folder, name)[::-1]
        assert np.isfinite(a).sum() == 74 + added
        assert np.isnan(a[0, 0]) and np.isnan(a[1, 1])  # 대각선으로 외부와 이어진다.
        if added:
            assert a[4, 2] == pytest.approx(10.4)
        if added == 5:
            np.testing.assert_allclose(a[5:7, 5:7], [[10.75, 10.85], [10.8, 10.9]])
        else:
            assert np.isnan(a[5:7, 5:7]).all()


@pytest.mark.parametrize("interval", [.1, .5, 1, 1.25])
def test_closed_contours_use_3d_elevations(tmp_path, interval):
    source = cloud(tmp_path / "산.las", plane(z=lambda i, j: 3 - max(abs(i-3), abs(j-3))))
    folder, stats = run(source, interval=interval)
    levels = []
    for line in ezdxf.readfile(folder / "contours.dxf").modelspace():
        assert line.is_3d_polyline and line.is_closed
        z = [p.z for p in line.points()]
        assert len(set(z)) == 1
        levels.append(z[0])
    assert len(levels) == stats["contours"]
    np.testing.assert_allclose(levels, np.arange(interval, 3, interval))


def test_flat_ground_has_no_artificial_contour(tmp_path):
    source = cloud(tmp_path / "평지.las", plane(z=lambda i, j: -4.5))
    folder, stats = run(source, interval=.1)
    assert stats["contours"] == 0 and not len(ezdxf.readfile(folder / "contours.dxf").modelspace())
    np.testing.assert_array_equal(raster(folder, "slope"), 0)


@pytest.mark.parametrize("epsg", [None, 4326, 2263, 4978])
def test_missing_geographic_feet_and_geocentric_crs_rejected(tmp_path, epsg):
    with pytest.raises(InputError, match="투영 좌표계"):
        run(cloud(tmp_path / "좌표.las", plane(), epsg))


@pytest.mark.parametrize("bad", [
    {"resolution": .009}, {"resolution": True}, {"resolution": 101}, {"interval": np.inf},
    {"interval": -1}, {"gap": np.nan}, {"gap": -1}, {"ground_class": 2.0}, {"ground_class": 256},
])
def test_invalid_settings_rejected_before_read(tmp_path, bad):
    with pytest.raises(InputError):
        terrain.build(tmp_path / "없음.las", tmp_path, **bad)


def test_grid_limits_and_inadequate_ground_are_not_silently_ignored(tmp_path, monkeypatch):
    source = cloud(tmp_path / "큰 영역.las", plane())
    with pytest.raises(InputError, match="지면 분류"):
        run(source, "다른 분류", ground_class=6)
    with pytest.raises(InputError, match="2 x 2"):
        run(source, "밀도 부족", resolution=.1)
    monkeypatch.setattr(terrain, "MAX_LEVELS", 3)
    with pytest.raises(InputError, match="등고선"):
        run(source, "등고", interval=.01)
    monkeypatch.setattr(terrain.shutil, "disk_usage", lambda folder: SimpleNamespace(free=1))
    with pytest.raises(InputError, match="여유 공간"):
        run(source, "저장소")
    monkeypatch.setattr(terrain, "MAX_CELLS", 48)
    with pytest.raises(InputError, match="처리 한도"):
        run(source, "칸 수")


def test_truncated_file_nonempty_destination_and_cancellation(tmp_path):
    source = cloud(tmp_path / "원본.las", plane())
    with pytest.raises(InputError, match="빈 폴더"):
        terrain.build(source, tmp_path)
    cancel = Event()
    cancel.set()
    with pytest.raises(CancelledError):
        run(source, "취소", cancel=cancel)
    source.write_bytes(source.read_bytes()[:-100])
    with pytest.raises(InputError):
        run(source, "잘린 원본")
