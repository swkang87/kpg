"""합성 카메라 2개, 미정렬 1장과 실측값을 아는 평탄한 점군·정사영상."""
import json
import math
from concurrent.futures import CancelledError
from threading import Event

import laspy
import numpy as np
from PIL import Image
from pyproj import CRS
import pytest

rasterio = pytest.importorskip("rasterio")
pytest.importorskip("scipy")

from conftest import csv_rows
from kpg import coverage
from kpg.config import InputError
from kpg.engine import CLOUD, ORTHO
from kpg.evidence import verify_result
from kpg.field_tasks import execute
from kpg.report import sha256

TOP = "opensfm/reconstruction.topocentric.json"


def _save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def demo(folder):
    """EPSG:32652 중앙 자오선과 적도 교차점 주변의 합성 ODX 프로젝트를 만든다."""
    (folder / "images").mkdir(parents=True, exist_ok=True)
    names = ["가.JPG", "나.jpg", "다.jpg"]
    for name in names:
        Image.new("RGB", (100, 100)).save(folder / "images" / name)
    camera = dict(projection_type="perspective", width=100, height=100, focal=1., k1=0., k2=0.)
    shots = {name: dict(camera="cam", rotation=[math.pi, 0, 0], translation=[-x, 6, 10])
             for x, name in zip((-2, 2), names)}
    _save(folder / TOP,
          [dict(reference_lla=dict(longitude=129., latitude=0., altitude=0.), shots=shots, cameras={"cam": camera})])
    _save(folder / "opensfm/stats/stats.json", dict(reconstruction_statistics=dict(
        reconstructed_shots_count=2, initial_shots_count=3, components=1)))
    _save(folder / "log.json", dict(images=3, success=True, stages=[dict(name="opensfm", messages=[
        dict(message="Cannot align 다.jpg", type="warning")])]))
    (folder / ORTHO).parent.mkdir()
    with rasterio.open(folder / ORTHO, "w", driver="GTiff", crs="EPSG:32652", width=12, height=12,
                       count=4, dtype="uint8", transform=rasterio.transform.from_origin(499994, 12, 1, 1)) as ds:
        values = np.full((4, 12, 12), 255, np.uint8)
        values[3, 0, :2] = 0
        values[3, 7, 8] = 0
        ds.write(values)
    (folder / CLOUD).parent.mkdir()
    x, y = np.meshgrid(np.arange(12), np.arange(12))
    keep = ~((x == 5) & (y == 6))
    cloud = laspy.create(point_format=7, file_version="1.4")
    cloud.header.add_crs(CRS.from_epsg(32652))
    cloud.x, cloud.y, cloud.z = x[keep] + 499994.5, y[keep] + .5, np.zeros(keep.sum())
    cloud.write(folder / CLOUD)
    return folder


@pytest.fixture
def project(tmp_path):
    return demo(tmp_path / "합성 사진")


def test_real_geometry_and_evidence(project, tmp_path):
    before = {p: sha256(p) for p in project.rglob("*") if p.is_file()}
    out = execute("coverage", tmp_path / "결과", inputs=dict(source=project),
                  options=dict(cell=1., min_views=2, min_density=1.))
    state = verify_result(out)
    s = state["summary"]
    assert s["estimated"] and s["projected"] == s["aligned"] == 2
    assert s["photos"] == 3 and s["missing"] == 1 and not s["absent_files"]
    assert s["cells"] == 142 and s["empty_cells"] == s["ortho_holes"] == 1
    assert s["in_grid_points"] == 141 and s["points"] == 143
    assert s["weak_cells"] == 84 and s["areas"] == 2
    assert s["low_views"] == 82 and s["low_density"] == 0
    assert s["input_files"][CLOUD.as_posix()] == before[project / CLOUD]
    photos = csv_rows(out / "photos.csv")
    assert photos[-1]["image"] == "다.jpg" and photos[-1]["status"] == "미정렬"
    assert "Cannot align" in photos[-1]["evidence"] and not photos[-1]["easting_m"]
    assert any("Cannot align" in entry["message"] for entry in csv_rows(out / "evidence.csv"))
    # UTM의 중앙 자오선 축척 0.9996을 반영한 2 m 서쪽, 6 m 북쪽의 카메라다.
    assert float(photos[0]["easting_m"]) == pytest.approx(500000 - 2*.9996, abs=.0001)
    assert float(photos[0]["northing_m"]) == pytest.approx(6*.9996, abs=.0001)
    assert float(photos[0]["heading_deg"]) == float(photos[0]["tilt_deg"]) == 0
    with rasterio.open(out / "coverage.tif") as ds:
        assert ds.crs.to_epsg() == 32652 and ds.xy(0, 0) == (499994.5, 11.5)
        views, density, flags, areas = ds.read()
        assert np.all(views[0, :2] == -9999) and not views[0, 2:].any()
        # 두 사진의 지상 폭은 각각 10 m, 공통 구간은 가운데 6 m다.
        np.testing.assert_array_equal(views[1:11], np.tile([1]*3 + [2]*6 + [1]*3, (10, 1)))
        assert flags[7, 8] == 8 and density[7, 8] == 1
        assert flags[5, 5] == 4 and density[5, 5] == 0
        assert np.count_nonzero(areas == 1) == 83 and areas[5, 5] == 2
    rows = csv_rows(out / "areas.csv")
    assert len(rows) == 2 and float(rows[0]["area_m2"]) == 83
    assert rows[1]["reason"] == "점군 공백" and len(csv_rows(out / "cells.csv")) == 142
    for name in ("review", "density", "coverage"):
        with Image.open(out / (name + ".png")) as image:
            assert image.size == (1200, 1280)
    assert {p: sha256(p) for p in project.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("kind", ["unavailable", "unsupported", "plain"])
def test_unknown_is_not_zero(project, kind, tmp_path):
    if kind == "unavailable":
        (project / TOP).unlink()
    if kind == "plain":
        (project / TOP).rename(project / "opensfm/reconstruction.json")
    if kind == "unsupported":
        data = json.loads((project / TOP).read_text(encoding="utf-8"))
        data[0]["cameras"]["cam"]["projection_type"] = "fisheye"
        _save(project / TOP, data)
    (project / "log.json").unlink()
    out = tmp_path / "검수"
    out.mkdir()
    s = coverage.build(project, out, cell=1., min_density=1.)
    assert not s["estimated"] and s["low_views"] is None and s["weak_cells"] == 2
    assert s["unknown"] == (3 if kind == "unavailable" else 0)
    assert s["missing"] == (0 if kind == "unavailable" else 1)
    assert any("로그 없음" in text for text in s["warnings"])
    with rasterio.open(out / "coverage.tif") as ds:
        assert np.all(ds.read(1) == ds.nodata)
        assert ds.read(2)[6, 6] == 1
    assert not csv_rows(out / "cells.csv")[0]["views"]


def test_observation_missing_file_and_disabled_density(project, tmp_path):
    (project / "images/가.JPG").unlink()
    out = tmp_path / "검수"
    out.mkdir()
    s = coverage.build(project, out, cell=4., min_views=1, min_density=0.)
    assert s["missing"] == s["absent_files"] == 1
    p = csv_rows(out / "photos.csv")[0]
    assert p["status"] == "정렬" and p["file_status"] == "없음"
    assert not s["weak_cells"] and not s["areas"] and not csv_rows(out / "areas.csv")


def test_heading_with_rotation_and_brown_camera(project, tmp_path):
    data = json.loads((project / TOP).read_text(encoding="utf-8"))
    shot = data[0]["shots"]["가.JPG"]
    # 화면 윗변이 동쪽을 가리키는 연직 사진.
    shot.update(rotation=[math.pi/math.sqrt(2), -math.pi/math.sqrt(2), 0], translation=[6, -2, 10])
    data[0]["cameras"]["cam"] = dict(projection_type="brown", width=100, height=100, focal_x=1.,
                                      focal_y=1., c_x=0., c_y=0., k1=0., k2=0., k3=0., p1=0., p2=0.)
    _save(project / TOP, data)
    out = tmp_path / "검수"
    out.mkdir()
    s = coverage.build(project, out, cell=1., min_views=2, min_density=2.)
    row = csv_rows(out / "photos.csv")[0]
    assert float(row["heading_deg"]) == pytest.approx(90, abs=.001)
    assert s["low_views"] == 82 and s["low_density"] == 141
    with rasterio.open(out / "coverage.tif") as ds:
        assert ds.read(3)[7, 8] == 10


@pytest.mark.parametrize("fault", ["crs", "stats", "bad_pose", "missing", "outside", "limits", "cancel"])
def test_errors_and_cancellation(project, tmp_path, fault):
    opts = {}
    if fault == "crs":
        with rasterio.open(project / ORTHO, "r+") as ds:
            ds.crs = "EPSG:5187"
    elif fault == "stats":
        _save(project / "opensfm/stats/stats.json",
              dict(reconstruction_statistics=dict(components=1, reconstructed_shots_count=3)))
    elif fault == "bad_pose":
        data = json.loads((project / TOP).read_text(encoding="utf-8"))
        data[0]["shots"]["가.JPG"]["translation"][0] = float("nan")
        _save(project / TOP, data)
    elif fault == "missing":
        (project / CLOUD).unlink()
    elif fault == "outside":
        with rasterio.open(project / ORTHO, "r+") as ds:
            ds.transform = rasterio.transform.from_origin(0, 12, 1, 1)
    elif fault == "limits":
        opts["min_views"] = 2.5
    else:
        opts["cancel"] = Event()
        opts["cancel"].set()
    out = tmp_path / "실패"
    out.mkdir()
    with pytest.raises(CancelledError if fault == "cancel" else InputError):
        coverage.build(project, out, **opts)
    assert not list(out.iterdir())
