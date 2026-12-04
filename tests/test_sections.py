# cross-sections: 경계석·측구·법면이 있는 합성 도로 점군에서 횡단 지반선을 뽑는다.
import re

import numpy as np
import pytest
import yaml

from conftest import csv_rows
from kpg.__main__ import main
from kpg.config import InputError
from kpg.dxf import Dxf
from kpg.sections import (Probe, evaluate, find_sides, fit_plane, height_offset, interpolate, resolve, simplify, split_runs,
                          station_name)

E0, N0 = 206800.0, 293000.0     # 중심선 시작점(EPSG:5187), 북쪽으로 진행
LENGTH = 50.0


def road_height(offset, station):
    """설계 횡단: 편경사 2% 차도(폭 3.5 m), 경계석 단차 0.20 m, 보도, 측구(바닥 -0.50 m), 법면 1:1.5."""
    base = 50.0 + 0.01 * station                # 종단 1%
    a = np.abs(offset)
    h = np.where(a <= 3.5, -0.02 * a, 0.0)                        # 차도
    h = np.where((a > 3.5) & (a <= 5.5), -0.07 + 0.20, h)         # 경계석 위 보도
    h = np.where((a > 5.5) & (a <= 6.0), -0.50, h)                # 측구 바닥
    h = np.where(a > 6.0, 0.13 + (a - 6.0) / 1.5, h)              # 법면
    return base + h


def make_cloud(rng, density=400, noise=0.005):
    count = int(density * 24 * (LENGTH + 4))
    offset = rng.uniform(-12, 12, count)
    station = rng.uniform(-2, LENGTH + 2, count)
    height = road_height(offset, station) + rng.normal(0, noise, count)
    return E0 + offset, N0 + station, height     # 북진이므로 오른쪽(+)이 동쪽


class Job:
    def __init__(self, base):
        self.base = base
        self.cfg = {
            "project": {"output_dir": "결과"},
            "pointcloud": {"file": "점군.txt", "crs": "EPSG:5187", "classes": "all"},
            "centerline": {"file": "중심선.csv"},
            "sections": {"interval_m": 20, "left_m": 10, "right_m": 10},
        }
        (base / "중심선.csv").write_text(f"X,Y\n{N0},{E0}\n{N0 + LENGTH},{E0}\n", encoding="utf-8")

    def run(self, ok=True):
        path = self.base / "설정.yaml"
        path.write_text(yaml.safe_dump(self.cfg, allow_unicode=True), encoding="utf-8")
        assert main(["cross-sections", "--config", str(path)]) == (0 if ok else 1)
        return sorted((self.base / "결과" / "cross-sections").iterdir())[-1]


@pytest.fixture
def job(tmp_path):
    base = tmp_path / "횡단 시험"
    base.mkdir()
    j = Job(base)
    e, n, h = make_cloud(np.random.default_rng(7))
    np.savetxt(base / "점군.txt", np.column_stack([e, n, h]), fmt="%.3f")
    return j


def profile_of(out, station):
    rows = [r for r in csv_rows(out / "section_profile.csv") if r["station"] == station]
    return [(float(r["offset_m"]), float(r["elevation_m"]), int(r["points"])) for r in rows]


def test_station_names_and_helpers():
    assert [station_name(s, 20) for s in (0, 20, 30, 47.25, 60)] == ["No.0", "No.1", "No.1+10", "No.2+7.25", "No.3"]
    line = [(0, 0, 1), (1, 0.001, 1), (2, 0, 1), (2.05, 0.2, 1), (3, 0.2, 1)]
    assert [p[0] for p in simplify(line, 0.01)] == [0, 2, 2.05, 3]
    runs = split_runs([(0, 1, 1), (0.1, 1, 1), (2, 3, 1), (2.1, 4, 1)], 0.5)
    assert [len(r) for r in runs] == [2, 2]
    assert interpolate(runs, 0.05) == 1 and interpolate(runs, 1.0) is None
    assert interpolate(runs, 2.05) == pytest.approx(3.5)


def test_sections_recover_curb_gutter_and_slope(job):
    out = job.run()
    summary = {r["station"]: r for r in csv_rows(out / "section_summary.csv")}
    assert list(summary) == ["No.0", "No.1", "No.2", "No.2+10"]        # 20 m 간격 + 끝점
    assert all(float(r["coverage"]) > 0.95 for r in summary.values())
    assert abs(float(summary["No.1"]["center_elevation_m"]) - 50.2) < 0.01     # 종단 1% x 20 m
    assert summary["No.1"]["azimuth_right_deg"] == "90.0"                      # 북진의 오른쪽은 동쪽
    runs = split_runs(profile_of(out, "No.1"), 0.5)
    # 꺾임점에서 떨어진 위치에서 설계 높이와 대조 (점 잡음 5 mm)
    for offset in (-9.0, -5.75, -4.5, -2.0, 0.0, 2.0, 4.5, 5.75, 9.0):
        assert abs(interpolate(runs, offset) - float(road_height(np.array(offset), 20.0))) < 0.015, offset
    curb = interpolate(runs, 3.6) - interpolate(runs, 3.4)            # 경계석 단차 0.20 m
    gutter = interpolate(runs, 5.4) - interpolate(runs, 5.75)         # 보도에서 측구 바닥까지 0.63 m
    assert abs(curb - 0.20) < 0.02 and abs(gutter - 0.63) < 0.02


def test_dxf_is_readable_and_layers(job):
    ezdxf = pytest.importorskip("ezdxf")
    job.cfg["sections"]["rows_per_column"] = 2
    out = job.run()
    doc = ezdxf.readfile(out / "sections.dxf")
    assert doc.dxfversion == "AC1009"
    msp = doc.modelspace()
    kinds = {}
    for entity in msp:
        kinds.setdefault((entity.dxftype(), entity.dxf.layer), []).append(entity)
    assert len(kinds[("POLYLINE", "KPG_GROUND")]) == 4
    assert len(kinds[("POINT", "KPG_POINTS")]) > 1000
    texts = {e.dxf.text for e in kinds[("TEXT", "KPG_TEXT")]}
    assert {"No.0", "No.1", "No.2", "No.2+10", "DL=48.00"} <= texts and any(t.startswith("GH=50.2") for t in texts)
    # 첫 횡단: 원점이 (중심, 기준고)이므로 도면 y + 기준고 = 실제 높이
    first = kinds[("POLYLINE", "KPG_GROUND")][0]
    points = [(v.dxf.location.x, v.dxf.location.y + 48.0) for v in first.vertices]
    assert points[0][0] < -9.9 and points[-1][0] > 9.9
    assert all(abs(z - float(road_height(np.array(x), 0.0))) < 0.03 for x, z in points if abs(abs(x) - 3.5) > 0.1
               and abs(abs(x) - 5.5) > 0.1 and abs(abs(x) - 6.0) > 0.1)
    assert len(points) < 60                                           # 직선 구간은 단순화된다
    # 세 번째 횡단은 두 번째 열에 놓인다.
    third = kinds[("POLYLINE", "KPG_GROUND")][2]
    assert min(v.dxf.location.x for v in third.vertices) > 10
    plan = ezdxf.readfile(out / "section_plan.dxf").modelspace()
    lines = [e for e in plan if e.dxftype() == "LINE"]
    assert len(lines) == 4 and abs(lines[1].dxf.start.x - (E0 - 10)) < 1e-3 and abs(lines[1].dxf.start.y - (N0 + 20)) < 1e-3


@pytest.mark.parametrize("record, outcome", [
    ("WKT1_GDAL", "same"), ("WKT1_ESRI", "same"), ("compound", "same"), ("renamed", "same"),
    ("EPSG:5186", "stop"), ("bessel", "stop"), ("local", "warn")])
def test_las_crs_record_is_compared_by_coordinates_not_by_text(job, record, outcome):
    # LAS는 좌표계를 옛 표기(WKT1)로 적는다. 같은 EPSG:5187이라도 글자로 견주면 '다르다'고 나와 멈췄다.
    laspy = pytest.importorskip("laspy")
    from laspy.vlrs.known import WktCoordinateSystemVlr
    from pyproj import CRS
    from pyproj.crs import CompoundCRS
    site = CRS.from_epsg(5187)
    wkt = {
        "WKT1_GDAL": site.to_wkt("WKT1_GDAL"), "WKT1_ESRI": site.to_wkt("WKT1_ESRI"),
        "compound": CompoundCRS(name="현장", components=[site, CRS.from_epsg(5193)]).to_wkt("WKT1_GDAL"),
        "renamed": site.to_wkt("WKT1_ESRI").replace("Korea_2000_Korea_East_Belt_2010", "Project_CS"),
        "EPSG:5186": CRS.from_epsg(5186).to_wkt("WKT1_GDAL"),
        "bessel": CRS.from_proj4("+proj=tmerc +lat_0=38 +lon_0=129 +k=1 +x_0=200000 +y_0=600000 +ellps=bessel "
                                 "+units=m").to_wkt("WKT1_GDAL"),
        "local": 'LOCAL_CS["Arbitrary (m)",UNIT["metre",1]]',
    }[record]
    e, n, h = make_cloud(np.random.default_rng(12), density=200)
    header = laspy.LasHeader(point_format=6, version="1.4")
    header.offsets, header.scales = [float(e.min()), float(n.min()), 0.0], [0.001, 0.001, 0.001]
    header.vlrs.append(WktCoordinateSystemVlr(wkt))
    header.global_encoding.wkt = True
    las = laspy.LasData(header)
    las.x, las.y, las.z = e, n, h
    las.write(job.base / "점군.laz")
    with laspy.open(job.base / "점군.laz") as reader:              # 적은 대로 읽히는지부터 확인
        assert reader.header.parse_crs() is not None
    job.cfg["pointcloud"] = {"file": "점군.laz", "crs": "EPSG:5187", "classes": "all"}
    out = job.run(ok=outcome != "stop")
    rows = csv_rows(out / "diagnostics.csv")
    if outcome == "stop":
        assert [r["level"] for r in rows] == ["ERROR"] and "m 차이" in rows[0]["message"]
    else:
        assert [r["code"] for r in rows if r["code"] == "cloud_crs"] == (["cloud_crs"] if outcome == "warn" else [])
        assert abs(interpolate(split_runs(profile_of(out, "No.1"), 0.5), 0.0) - float(road_height(np.array(0.0), 20.0))) < 0.015


def test_las_in_utm_with_ground_class(job):
    laspy = pytest.importorskip("laspy")
    from pyproj import CRS, Transformer
    e, n, h = make_cloud(np.random.default_rng(11))
    ue, un = Transformer.from_crs("EPSG:5187", "EPSG:32652", always_xy=True).transform(e, n)
    header = laspy.LasHeader(point_format=3, version="1.2")
    header.offsets, header.scales = [float(ue.min()), float(un.min()), 0.0], [0.001, 0.001, 0.001]
    header.add_crs(CRS.from_epsg(32652))
    las = laspy.LasData(header)
    las.x, las.y, las.z = ue, un, h
    classes = np.full(len(e), 2, dtype=np.uint8)
    classes[::4] = 5                                  # 식생으로 분류된 점은 3 m 위에 띄운다
    las.z = np.where(classes == 5, h + 3.0, h)
    las.classification = classes
    las.write(job.base / "점군.laz")
    job.cfg["pointcloud"] = {"file": "점군.laz", "crs": "EPSG:32652", "classes": [2]}
    out = job.run()
    runs = split_runs(profile_of(out, "No.1"), 0.5)
    for offset in (-9.0, -2.0, 0.0, 4.5, 9.0):
        assert abs(interpolate(runs, offset) - float(road_height(np.array(offset), 20.0))) < 0.015, offset
    # 좌표계를 잘못 적으면 점군에 기록된 값과 달라 멈춘다.
    job.cfg["pointcloud"]["crs"] = "EPSG:5187"
    out = job.run(ok=False)
    assert "좌표계" in (out / "diagnostics.csv").read_text(encoding="utf-8")
    # 없는 분류를 고르면 멈춘다.
    job.cfg["pointcloud"].update(crs="EPSG:32652", classes=[9])
    out = job.run(ok=False)
    assert "분류 [9]인 점이 없습니다" in (out / "diagnostics.csv").read_text(encoding="utf-8")


def test_gaps_empty_sections_and_bad_inputs(job):
    e, n, h = make_cloud(np.random.default_rng(3))
    keep = ~((e - E0 > 2.0) & (e - E0 < 4.0)) & (n - N0 < 35)        # 오른쪽 2~4 m 비움, 35 m 이후 점 없음
    np.savetxt(job.base / "점군.txt", np.column_stack([e, n, h])[keep], fmt="%.3f")
    out = job.run()
    summary = {r["station"]: r for r in csv_rows(out / "section_summary.csv")}
    assert summary["No.1"]["gaps"] == "1" and 1.9 < float(summary["No.1"]["largest_gap_m"]) < 2.2
    assert summary["No.2"]["note"] == "점 없음" and summary["No.2+10"]["points"] == "0"
    codes = [r["code"] for r in csv_rows(out / "diagnostics.csv")]
    assert codes.count("section_empty") == 2
    job.cfg["sections"]["min_coverage"] = 0.95
    out = job.run()
    assert "section_coverage" in {r["code"] for r in csv_rows(out / "diagnostics.csv")}
    # 좌표계가 달라 겹치지 않는 경우
    (job.base / "중심선.csv").write_text("X,Y\n500000,200000\n500050,200000\n", encoding="utf-8")
    out = job.run(ok=False)
    assert "하나도 없습니다" in (out / "diagnostics.csv").read_text(encoding="utf-8")
    del job.cfg["sections"]["left_m"]
    out = job.run(ok=False)
    assert "left_m" in (out / "diagnostics.csv").read_text(encoding="utf-8")


def test_bent_centerline_uses_bisector(job):
    # 북진 20 m 뒤 동쪽으로 꺾임. 꼭짓점(No.1)의 횡단은 이등분 방향(오른쪽 = 남동)
    (job.base / "중심선.csv").write_text(f"X,Y\n{N0},{E0}\n{N0 + 20},{E0}\n{N0 + 20},{E0 + 20}\n", encoding="utf-8")
    job.cfg["sections"].update(left_m=3, right_m=3)
    out = job.run()
    summary = {r["station"]: r for r in csv_rows(out / "section_summary.csv")}
    assert list(summary) == ["No.0", "No.1", "No.2"]
    assert (summary["No.1"]["azimuth_right_deg"], summary["No.2"]["azimuth_right_deg"]) == ("135.0", "180.0")


def test_stations_tolerate_millimetre_rounding(job):
    """좌표를 mm로 적으면 길이가 측점 간격의 배수에서 1 mm쯤 어긋난다. 그 차이로 횡단 방향이나 측점 수가 바뀌면 안 된다."""
    a, b = np.radians(37.0), np.radians(52.0)
    v1 = (round(E0 + 20 * np.sin(a), 3), round(N0 + 20 * np.cos(a), 3))                 # 첫 구간 20.00005 m
    v2 = (round(v1[0] + 40.0006 * np.sin(b), 3), round(v1[1] + 40.0006 * np.cos(b), 3))  # 전체 60.0007 m
    assert abs(np.hypot(v1[0] - E0, v1[1] - N0) - 20) > 1e-5
    (job.base / "중심선.csv").write_text(f"X,Y\n{N0},{E0}\n{v1[1]},{v1[0]}\n{v2[1]},{v2[0]}\n", encoding="utf-8")
    job.cfg["sections"].update(left_m=3, right_m=3)
    summary = csv_rows(job.run() / "section_summary.csv")
    # 꼭짓점 위의 No.1은 앞뒤 방향(37도, 52도)의 이등분 방향 + 90도. 끝점(60.0007 m)은 No.3과 같은 자리라 따로 만들지 않는다.
    assert [r["station"] for r in summary] == ["No.0", "No.1", "No.2", "No.3"]
    assert float(summary[1]["azimuth_right_deg"]) == pytest.approx(134.5, abs=0.01)
    assert (float(summary[1]["center_easting_m"]), float(summary[1]["center_northing_m"])) == v1
    # 간격에 맞지 않는 끝점(60.001 m)은 그대로 측점이 된다.
    job.cfg["sections"]["interval_m"] = 25
    assert [r["station_m"] for r in csv_rows(job.run() / "section_summary.csv")] == ["0.0", "25.0", "50.0", "60.001"]


def test_bad_settings_and_damaged_clouds_stop_with_a_message(job):
    laspy = pytest.importorskip("laspy")

    def message(**changes):
        saved = yaml.safe_dump(job.cfg, allow_unicode=True)
        for path, value in changes.items():
            group, key = path.split("__")
            job.cfg.setdefault(group, {})[key] = value
        text = (job.run(ok=False) / "diagnostics.csv").read_text(encoding="utf-8-sig")
        job.cfg = yaml.safe_load(saved)
        return text
    # 정수여야 하는 값에 소수를 넣으면 예전에는 0으로 나누기 오류로 죽거나 조용히 버림되었다.
    assert "rows_per_column: 1 이상의 정수" in message(sections__rows_per_column=0.5)
    assert "min_points_per_bin: 1 이상의 정수" in message(sections__min_points_per_bin=2.7)
    write_measured(job)
    assert "measured.min_points: 6 이상의 정수" in message(measured__min_points=0.5)
    assert "measured.min_points: 6 이상의 정수" in message(measured__min_points=3)
    del job.cfg["measured"]
    # 측점이 하나도 생기지 않는 설정
    assert "측점이 하나도 없습니다" in message(sections__start_station_m=5, sections__interval_m=100, sections__include_ends=False)
    # 숫자가 아닌 값이 든 텍스트 점군
    e, n, h = make_cloud(np.random.default_rng(2), density=20)
    h[::50] = np.nan
    np.savetxt(job.base / "구멍.txt", np.column_stack([e, n, h]), fmt="%.3f")
    assert "숫자가 아닌 값(nan, inf)이" in message(pointcloud__file="구멍.txt")
    # E N H R G B: 넷째 열(R)을 분류로 읽지 않는다. 분류를 고르면 분류 열이 없다고 멈춘다.
    h = np.nan_to_num(h, nan=50.0)
    np.savetxt(job.base / "색.txt", np.column_stack([e, n, h, e * 0 + 2, e * 0 + 9, e * 0 + 9]), fmt="%.3f")
    assert "분류 열이 없습니다" in message(pointcloud__file="색.txt", pointcloud__classes=[2])
    np.savetxt(job.base / "강도.txt", np.column_stack([e, n, h, e * 0 + 0.5]), fmt="%.3f")
    assert "넷째 열은 분류 번호" in message(pointcloud__file="강도.txt")
    # 복사가 중간에 끊긴 LAS: 점 기록 경계에서 잘리면 laspy는 오류 없이 앞부분만 준다.
    header = laspy.LasHeader(point_format=3, version="1.2")
    header.offsets, header.scales = [E0, N0, 0.0], [0.001, 0.001, 0.001]
    las = laspy.LasData(header)
    order = np.argsort(n)
    las.x, las.y, las.z = e[order], n[order], h[order]
    las.write(job.base / "온전.las")
    raw = (job.base / "온전.las").read_bytes()
    with laspy.open(job.base / "온전.las") as reader:
        start, size, total = reader.header.offset_to_point_data, reader.header.point_format.size, reader.header.point_count
    (job.base / "잘림.las").write_bytes(raw[:start + int(total * 0.6) * size])
    assert f"잘렸습니다: 머리글의 점 수 {total}개, 실제로 읽은 점 {int(total * 0.6)}개" in message(pointcloud__file="잘림.las")
    (job.base / "중간.las").write_bytes(raw[:start + int(total * 0.6) * size + 7])
    assert "점군 파일을 읽지 못했습니다" in message(pointcloud__file="중간.las")
    (job.base / "가짜.laz").write_bytes(b"this is not a point cloud " * 40)
    assert "점군 파일을 읽지 못했습니다" in message(pointcloud__file="가짜.laz")
    job.cfg["pointcloud"]["file"] = "온전.las"
    job.run()
    # 도면에는 nan이나 inf를 쓰지 않는다.
    with pytest.raises(InputError):
        Dxf().line("0", 0.0, float("nan"), 1.0, 1.0)


def test_stray_points_stay_inside_their_own_sheet(job):
    ezdxf = pytest.importorskip("ezdxf")
    # 분류하지 않은 점군의 공중 잡점(지면 위 8~15 m)은 도면에서 위쪽 횡단의 틀 안에 찍히면 안 된다.
    rng = np.random.default_rng(4)
    e, n, h = make_cloud(rng)
    stray = rng.random(len(h)) < 0.01
    h[stray] += rng.uniform(8, 15, int(stray.sum()))
    np.savetxt(job.base / "점군.txt", np.column_stack([e, n, h]), fmt="%.3f")
    job.cfg["sections"]["rows_per_column"] = 2
    out = job.run()
    summary = csv_rows(out / "section_summary.csv")
    space = ezdxf.readfile(out / "sections.dxf").modelspace()
    frames = sorted((e.dxf.start.x, e.dxf.start.y, e.dxf.end.y) for e in space if (e.dxftype(), e.dxf.layer) == ("LINE", "KPG_CENTER"))
    points = [e.dxf.location for e in space if e.dxftype() == "POINT"]
    assert len(frames) == 4 and len(points) > 1000
    assert sum(int(r["points"]) for r in summary) > len(points)                     # 틀 밖의 잡점은 그리지 않았다
    # 예전에는 아래 횡단의 잡점이 틀 사이의 빈 곳과 위쪽 횡단의 틀 안에 찍혔다. 이제 모든 점이 어느 한 틀 안에 있다.
    assert all(any(abs(p.x - x) <= 10.001 and low - 1e-6 <= p.y <= high + 1e-6 for x, low, high in frames) for p in points)


# ---- 실측 횡단 대조 ----

# 꺾임선(경계석 ±3.5, 측구 벽 ±5.5·±6.0)에서 3 cm 떨어진 점을 포함한다. 실측은 꺾임선에 찍는 것이 보통이다.
MEASURED_OFFSETS = (-9.0, -6.03, -5.97, -5.75, -5.53, -5.47, -4.5, -3.53, -3.47, -2.0, 0.0,
                    2.0, 3.47, 3.53, 4.5, 5.47, 5.53, 5.75, 5.97, 6.03, 9.0)
NAMES = [f"P{i:02d}" for i in range(1, len(MEASURED_OFFSETS) + 1)]


def own_side(offset):
    """그 실측점이 놓인 면이 어느 쪽에 있는가. 꺾임선에서 먼 점은 양쪽이 같은 면이다."""
    for edge in (3.5, 5.5, 6.0):
        if abs(abs(offset) - edge) < 0.05:
            return "왼쪽" if offset < (edge if offset > 0 else -edge) else "오른쪽"
    return "양쪽"


def write_measured(job, extra=(), shift=0.0, station=20.0):
    """측점 20 m(No.1) 횡단을 GPS로 잰 것처럼 만든다. 횡단선에서 앞뒤로 0.3 m씩 벗어나게 한다."""
    lines = ["점명,X,Y,H"]
    for i, (name, offset) in enumerate(zip(NAMES, MEASURED_OFFSETS)):
        along = station + (0.3 if i % 2 else -0.3)
        height = float(road_height(np.array(offset), along)) + shift
        lines.append(f"{name},{N0 + along:.3f},{E0 + offset:.3f},{height:.3f}")
    lines += list(extra)
    (job.base / "실측.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    job.cfg["measured"] = {"file": "실측.csv"}


def test_measured_points_match_cloud_and_are_drawn(job, capsys):
    ezdxf = pytest.importorskip("ezdxf")
    write_measured(job, extra=[
        f"밖1,{N0 + 30:.3f},{E0 + 2:.3f},{float(road_height(np.array(2.0), 30.0)):.3f}",    # 횡단선 사이
        f"밖2,{N0 + 20:.3f},{E0 + 30:.3f},60.000",                                          # 점군 밖
    ])
    out = job.run()
    rows = {r["point"]: r for r in csv_rows(out / "measured_compare.csv")}
    assert len(rows) == 23
    for name, offset in zip(NAMES, MEASURED_OFFSETS):
        r = rows[name]
        assert r["station"] == "No.1" and float(r["offset_m"]) == pytest.approx(offset)
        assert abs(float(r["line_distance_m"])) == pytest.approx(0.3)
        assert float(r["centerline_station_m"]) == pytest.approx(20.0, abs=0.31)
        # 꺾임선 옆의 점도 자기 면의 높이와 비교되므로 높이 차가 1 cm 안이다(점 잡음 5 mm).
        assert abs(float(r["dh_m"])) < 0.01 and r["basis"] == own_side(offset), (name, r)
        assert float(r["cloud_se_m"]) < 0.005
    assert abs(abs(float(rows["P08"]["cloud_step_m"])) - 0.20) < 0.015          # 경계석 양쪽 면의 높이 차
    # 횡단선에서 먼 점은 높이만 대조하고, 점군 밖의 점은 경고한다.
    assert rows["밖1"]["station"] == "" and abs(float(rows["밖1"]["dh_m"])) < 0.01
    assert float(rows["밖1"]["centerline_station_m"]) == pytest.approx(30.0)
    assert rows["밖2"]["dh_m"] == "" and rows["밖2"]["note"] == "주변에 점 없음"
    warnings = {r["code"]: r["message"] for r in csv_rows(out / "diagnostics.csv")}
    assert "extra_stations_m" in warnings["measured_unassigned"] and "20, 30 m" in warnings["measured_unassigned"]
    assert "measured_no_cloud" in warnings
    # 단차: 경계석 2곳(0.20 m)과 측구 벽 4곳(0.63, 0.65 m)
    steps = csv_rows(out / "measured_steps.csv")
    assert [(r["left_point"], r["right_point"]) for r in steps] == [
        ("P02", "P03"), ("P05", "P06"), ("P08", "P09"), ("P13", "P14"), ("P16", "P17"), ("P19", "P20")]
    # 실측 단차 = 오른쪽 점 높이 - 왼쪽 점 높이 (두 점이 횡단선 앞뒤로 0.6 m 떨어져 종단 1%만큼 6 mm가 더해진다)
    assert all(float(r["measured_step_m"]) == pytest.approx(
        float(rows[r["right_point"]]["measured_h_m"]) - float(rows[r["left_point"]]["measured_h_m"])) for r in steps)
    assert [round(abs(float(r["measured_step_m"])), 1) for r in steps] == [0.7, 0.6, 0.2, 0.2, 0.6, 0.7]
    assert all(abs(float(r["diff_m"])) < 0.012 and float(r["width_m"]) == pytest.approx(0.06) for r in steps)
    summary = {r["station"]: r for r in csv_rows(out / "measured_summary.csv")}
    assert list(summary) == ["No.1", "(횡단 밖)", "전체"]
    assert (summary["No.1"]["points"], summary["No.1"]["compared"], summary["No.1"]["steps"]) == ("21", "21", "6")
    assert (summary["전체"]["points"], summary["전체"]["compared"]) == ("23", "22")
    assert float(summary["전체"]["rmse_dh_m"]) < 0.006 and float(summary["전체"]["rmse_step_diff_m"]) < 0.008
    printed = capsys.readouterr().out
    assert "실측 대조 22/23점" in printed and "단차 대조 6곳" in printed
    # 도면: No.1에 실측선 1개, 실측점마다 원과 세로로 쓴 높이 차
    kinds = {}
    for entity in ezdxf.readfile(out / "sections.dxf").modelspace():
        kinds.setdefault((entity.dxftype(), entity.dxf.layer), []).append(entity)
    line, = kinds[("POLYLINE", "KPG_MEASURED")]
    points = [(v.dxf.location.x, v.dxf.location.y) for v in line.vertices]
    datum = float({r["station"]: r for r in csv_rows(out / "section_summary.csv")}["No.1"]["datum_m"])
    center = kinds[("LINE", "KPG_CENTER")][1].dxf.start               # 두 번째 횡단(No.1)의 (중심, 기준고)
    assert [round(x - center.x, 3) for x, _ in points] == list(MEASURED_OFFSETS)
    assert [round(y - center.y + datum, 3) for _, y in points] == [float(rows[n]["measured_h_m"]) for n in NAMES]
    assert len(kinds[("CIRCLE", "KPG_MEASURED")]) == 21
    labels = kinds[("TEXT", "KPG_MEASURED_TEXT")]
    assert len(labels) == 21 and all(e.dxf.text[0] in "+-" and e.dxf.rotation == 90 for e in labels)
    # 6 cm 간격으로 붙은 두 점의 글자는 하나를 점 아래에 써서 겹치지 않게 한다.
    assert labels[7].dxf.insert.y > points[7][1] and labels[8].dxf.insert.y < points[8][1]


def test_measured_shows_height_bias_and_rejects_bad_rows(job):
    # 실측이 점군보다 5 cm 낮으면(점군이 5 cm 높으면) 평균 차가 +0.05로 나오고, 모양 차(표준편차)와 단차는 그대로다.
    write_measured(job, shift=-0.05)
    out = job.run()
    rows = {r["point"]: r for r in csv_rows(out / "measured_compare.csv")}
    assert all(abs(float(r["dh_m"]) - 0.05) < 0.01 for r in rows.values())
    total = {r["station"]: r for r in csv_rows(out / "measured_summary.csv")}["전체"]
    assert abs(float(total["mean_dh_m"]) - 0.05) < 0.003 and float(total["std_dh_m"]) < 0.006
    assert float(total["rmse_dh_m"]) > 0.045 and float(total["rmse_step_diff_m"]) < 0.008
    # 점군이 단차(0.20, 0.63 m)의 절반 넘게 밀려 있어도 단차 위의 실측점은 자기 면과 비교된다.
    # 예전에는 실측 높이에 그냥 가까운 면을 골라, 0.40 m 밀리면 단차 차이 RMSE가 0.5 m로 나왔다.
    for shift in (-0.40, 25.0):
        write_measured(job, shift=shift)
        out = job.run()
        total = {r["station"]: r for r in csv_rows(out / "measured_summary.csv")}["전체"]
        assert abs(float(total["mean_dh_m"]) + shift) < 0.003 and float(total["std_dh_m"]) < 0.006
        assert float(total["rmse_step_diff_m"]) < 0.008 and total["compared"] == "21"
        noted = re.search(r"높이 치우침 추정 ([+-][0-9.]+) m \(실측점 21/21개", (out / "run_log.txt").read_text(encoding="utf-8"))
        assert float(noted.group(1)) == pytest.approx(-shift, abs=0.005)
    # 머리글만 있는 실측 파일은 대조 없이 성공하지 않고 멈춘다.
    (job.base / "실측.csv").write_text("점명,X,Y,H\n", encoding="utf-8")
    out = job.run(ok=False)
    assert "자료 행이 없습니다" in (out / "diagnostics.csv").read_text(encoding="utf-8")
    # 숫자가 아닌 높이, 중복 점명은 오류로 멈춘다.
    write_measured(job, extra=["P01,293020.0,206800.0,50.0", "Q1,293020.0,206801.0,높이"])
    out = job.run(ok=False)
    errors = [r for r in csv_rows(out / "diagnostics.csv") if r["code"] == "measured_row"]
    assert len(errors) == 2 and not (out / "measured_compare.csv").exists()
    # 열 이름이 다른 내보내기는 설정으로 맞춘다(번호 지정, 머리글 없음, 공백 구분).
    (job.base / "실측.csv").write_text(f"1 {N0 + 20:.3f} {E0:.3f} 50.200 CL\n", encoding="utf-8")
    job.cfg["measured"].update(has_header=False, delimiter=" ", field_count=5,
                               columns={"name": 1, "x_north": 2, "y_east": 3, "h": 4})
    out = job.run()
    row, = csv_rows(out / "measured_compare.csv")
    assert row["station"] == "No.1" and abs(float(row["dh_m"])) < 0.01 and row["basis"] == "양쪽"
    assert csv_rows(out / "measured_steps.csv") == []
    job.cfg["measured"].update(radius_m=0.08)
    out = job.run(ok=False)
    assert "guard_m의 3배" in (out / "diagnostics.csv").read_text(encoding="utf-8")
    # X와 Y가 바뀐 실측 파일: 모든 점이 점군 밖이므로 경고가 아니라 오류로 멈춘다.
    write_measured(job)
    job.cfg["measured"]["columns"] = {"name": "점명", "x_north": "Y", "y_east": "X", "h": "H"}
    out = job.run(ok=False)
    assert "하나도 없습니다" in (out / "diagnostics.csv").read_text(encoding="utf-8")


def patch(surface, rng, density=5000, keep=None, noise=0.005):
    """원점 둘레 0.8 m 정사각형 점군 조각(진행 방향은 북쪽). surface(u)는 횡단 방향 거리의 함수다."""
    count = int(rng.poisson(density * 0.64))
    u, v = rng.uniform(-0.4, 0.4, count), rng.uniform(-0.4, 0.4, count)
    z = surface(u) + rng.normal(0, noise, count)
    if keep is not None:
        u, v, z = u[keep(u)], v[keep(u)], z[keep(u)]
    return u, v, z


def probe_at(surface, height, rng, **options):
    """원점에 놓인 실측점 하나의 대조 결과."""
    probe = Probe("p", 0.0, 0.0, height, parts=[patch(surface, rng, **options)], tangent=(0.0, 1.0))
    return evaluate(probe, 0.30, 0.03, 0.03, 0.03, 10)


def test_measured_height_uses_the_facet_on_each_side():
    rng = np.random.default_rng(21)
    # 모서리가 4 cm 폭으로 뭉개진 0.20 m 단차. 위에서 재면 오른쪽 면, 아래에서 재면 왼쪽 면과 비교한다.
    step = lambda u: np.clip((u + 0.02) / 0.04, 0, 1) * 0.20
    top, bottom = probe_at(step, 0.20, rng), probe_at(step, 0.0, rng)
    assert top["basis"] == "오른쪽" and abs(top["dh_m"]) < 0.005 and abs(top["cloud_step_m"] - 0.20) < 0.01
    assert bottom["basis"] == "왼쪽" and abs(bottom["dh_m"]) < 0.005
    # 법면 끝(평지에서 1:1.5 경사로 꺾임): 양쪽 면을 실측점까지 늘이면 같은 높이다. 한 평면으로 맞추면 2 cm쯤 뜬다.
    toe = probe_at(lambda u: np.where(u > 0, u / 1.5, 0.0), 0.0, rng)
    assert toe["basis"] == "양쪽" and abs(toe["dh_m"]) < 0.005
    # 폭 15 cm인 경계석 윗면: 그 너머의 다른 높이 면이 섞이기 전에 반경 넓히기를 멈춘다.
    curb = probe_at(lambda u: np.where(u < 0, 0.0, np.where(u < 0.15, 0.20, 0.05)), 0.20, rng)
    assert curb["basis"] == "오른쪽" and abs(curb["dh_m"]) < 0.005 and curb["right_radius_m"] <= 0.135
    assert curb["left_radius_m"] == 0.30
    # 한쪽에만 점이 있으면 그쪽 면을, 점이 모자라면 값을 내지 않는다.
    edge = probe_at(lambda u: 0.02 * u, 0.0, rng, keep=lambda u: u < 0)
    assert edge["basis"] == "왼쪽만" and abs(edge["dh_m"]) < 0.005 and "right_h_m" not in edge
    # 한쪽뿐인 데다 두 높이의 면이 섞여 있으면 높이를 내지 않는다.
    mixed = probe_at(lambda u: np.where((u * 1000).astype(int) % 2 == 0, 0.0, 0.6), 0.0, rng, density=200, keep=lambda u: u < 0)
    assert "dh_m" not in mixed and "한 평면을 이루지 않음" in mixed["note"]
    # 평면은 잡혔지만 실측점에서 멀리 떨어진 점들뿐이라 늘인 높이가 불확실하면 내지 않는다.
    far = probe_at(lambda u: u / 1.5, 0.0, rng, density=2000, keep=lambda u: u < -0.25, noise=0.01)
    assert "dh_m" not in far and "불확실" in far["note"] and far["cloud_se_m"] > 0.02
    sparse = probe_at(lambda u: 0 * u, 0.0, rng, density=10)
    assert "dh_m" not in sparse and "점이 거의 없음" in sparse["note"]


def test_measured_does_not_report_a_neighbouring_facet():
    """독립 검토(2026-12-04)에서 나온 경우들. 점이 드물어 실측점이 놓인 면이 안 잡히면 값을 내지 않아야 한다."""
    rng = np.random.default_rng(5)
    kerb = lambda u: np.where(u < 0, 0.0, np.where(u < 0.15, 0.20, 0.05))     # 폭 15 cm 경계석 윗면, 실측은 윗면 모서리
    for density, least in ((1000, 195), (500, 170), (300, 80)):
        results = [probe_at(kerb, 0.20, rng, density=density) for _ in range(200)]
        reported = [r for r in results if "dh_m" in r]
        # 예전에는 500점/m2에서 10개 중 3~4개가 +6 cm(윗면과 그 너머 면이 섞인 평면)나 -20 cm(차도 면)로 나왔다.
        assert sum(abs(r["dh_m"]) > 0.03 for r in reported) <= 4 and len(reported) >= least, density
        assert all("평면으로 잡히지 않아" in r["note"] or "불확실" in r["note"] for r in results if "dh_m" not in r)
    # 잡음이 큰 드문 점군의 법면: 중앙값으로 대신하지 않으므로(경사만큼 틀린다) 낸 값은 표준오차 범위 안에 있다.
    results = [probe_at(lambda u: u / 1.5, 0.0, rng, density=150, noise=0.02) for _ in range(200)]
    reported = [r for r in results if "dh_m" in r]
    assert len(reported) > 120 and sum(abs(r["dh_m"]) > 0.05 for r in reported) <= 2
    assert all(r["cloud_se_m"] <= 0.02 for r in reported)
    # 한 줄로 늘어선 점에는 평면이 정해지지 않는다.
    line = np.linspace(0.05, 0.25, 12)
    assert fit_plane(line, 2 * line, 0.1 * line) is None and fit_plane(line[:5], line[:5] ** 2, line[:5]) is None
    # 걸러 내기가 여섯 번째 반복에서 끝나도 돌려주는 평면은 남긴 점에 맞춘 것이다(잔차 표준편차가 그 평면의 것).
    u, v = rng.uniform(-0.3, 0.3, 400), rng.uniform(-0.3, 0.3, 400)
    z = 0.1 * u + np.where(rng.random(400) < 0.3, rng.uniform(0.02, 0.5, 400), rng.normal(0, 0.004, 400))
    fit = fit_plane(u, v, z)
    residual = np.abs(z - np.column_stack([np.ones(400), u, v]) @ fit["plane"])
    kept = np.sort(residual)[:round(400 * (1 - fit["dropped"]))]
    assert fit["rough"] == pytest.approx(float(np.sqrt((kept ** 2).sum() / (len(kept) - 3))), rel=0.02)


def test_height_offset_keeps_steps_independent_of_a_vertical_shift():
    """점군 전체가 단차의 절반 넘게 위아래로 밀려 있어도 단차 위 실측점은 자기 면과 비교한다."""
    step = lambda u: np.where(u > 0, 0.20, 0.0)
    for shift in (0.0, 0.15, -0.15, 0.40, -25.0):
        rng = np.random.default_rng(8)
        probes = []
        for k, (surface, height) in enumerate(((step, 0.20), (step, 0.0), (lambda u: 0.02 * u, 0.0), (lambda u: 0 * u, 0.0)) * 3):
            u, v, z = patch(surface, rng, density=2000)
            probes.append(Probe(f"p{k}", 0.0, 0.0, height, parts=[(u, v, z + shift)], tangent=(0.0, 1.0)))
            find_sides(probes[-1], 0.30, 0.03, 0.03, 10)
        offset, agreed = height_offset(probes, 0.03)
        assert offset == pytest.approx(shift, abs=0.005) and agreed == 12
        for p in probes:
            resolve(p, offset, 0.03, 0.02)
        assert [p.result["basis"] for p in probes] == ["오른쪽", "왼쪽", "양쪽", "양쪽"] * 3
        assert all(abs(p.result["dh_m"] - shift) < 0.005 for p in probes)
    # 모든 실측점이 같은 단차의 위쪽에만 있으면 두 값이 같은 수로 모인다. 그때는 0에 가까운 쪽을 고른다.
    probes = [Probe(f"p{k}", 0.0, 0.0, 0.20, parts=[patch(step, rng, density=2000)], tangent=(0.0, 1.0)) for k in range(4)]
    for p in probes:
        find_sides(p, 0.30, 0.03, 0.03, 10)
    assert height_offset(probes, 0.03)[0] == pytest.approx(0.0, abs=0.005)
    assert height_offset([Probe("빈", 0.0, 0.0, 0.0)], 0.03) == (None, 0)


# ---- 여러 점군의 횡단 비교 (compare-sections) ----

def compare(job, *runs, ok=True):
    path = job.base / "설정.yaml"
    path.write_text(yaml.safe_dump(job.cfg, allow_unicode=True), encoding="utf-8")
    args = [part for label, folder in runs for part in ("--run", f"{label}={folder}")]
    assert main(["compare-sections", "--config", str(path), *args]) == (0 if ok else 1)
    return sorted((job.base / "결과" / "compare-sections").iterdir())[-1]


def test_compare_sections_of_two_clouds(job, capsys):
    ezdxf = pytest.importorskip("ezdxf")
    write_measured(job)
    first = job.run()
    # 두 번째 점군: 전체가 3 cm 높고 경계석 단차가 0.20 m가 아니라 0.17 m로 낮게 나온 경우
    e, n, h = make_cloud(np.random.default_rng(8))
    on_walk = (np.abs(e - E0) > 3.5) & (np.abs(e - E0) <= 5.5)
    np.savetxt(job.base / "점군2.txt", np.column_stack([e, n, h + 0.03 - 0.03 * on_walk]), fmt="%.3f")
    job.cfg["pointcloud"]["file"] = "점군2.txt"
    second = job.run()
    capsys.readouterr()
    out = compare(job, ("PIX4D", first), ("ODX_A", second))
    printed = capsys.readouterr().out
    assert "PIX4D: 실측 21점" in printed and "ODX_A: 실측 21점" in printed and "PIX4D 지반선과의 차" in printed
    summary = {r["run"]: r for r in csv_rows(out / "compare_summary.csv")}
    assert list(summary) == ["PIX4D", "ODX_A"] and summary["PIX4D"]["reference"] == "" and summary["ODX_A"]["reference"] == "PIX4D"
    assert abs(float(summary["PIX4D"]["mean_dh_m"])) < 0.003 and float(summary["PIX4D"]["rmse_step_diff_m"]) < 0.008
    # 차도·측구·법면 17점은 +0.03, 보도 4점은 0 -> 평균 약 +0.024. 경계석 단차 2곳만 0.03 m 틀린다.
    assert abs(float(summary["ODX_A"]["mean_dh_m"]) - 0.03 * 17 / 21) < 0.004
    assert (summary["ODX_A"]["measured_points"], summary["ODX_A"]["steps"]) == ("21", "6")
    assert abs(float(summary["ODX_A"]["max_abs_step_diff_m"]) - 0.03) < 0.01
    assert abs(float(summary["ODX_A"]["profile_mean_m"]) - 0.03 * 16 / 20) < 0.004        # 폭 20 m 중 보도 4 m는 차이 0
    by_run = {r["point"]: r for r in csv_rows(out / "measured_by_run.csv")}
    assert abs(float(by_run["P11"]["dh_ODX_A_m"]) - 0.03) < 0.01 and abs(float(by_run["P11"]["dh_PIX4D_m"])) < 0.01
    assert abs(float(by_run["P07"]["dh_ODX_A_m"])) < 0.01 and by_run["P11"]["basis_ODX_A"] == "양쪽"
    steps = {(r["left_point"], r["right_point"]): r for r in csv_rows(out / "steps_by_run.csv")}
    assert abs(float(steps[("P08", "P09")]["diff_ODX_A_m"]) - 0.03) < 0.012 and abs(float(steps[("P08", "P09")]["diff_PIX4D_m"])) < 0.012
    assert abs(float(steps[("P02", "P03")]["diff_ODX_A_m"])) < 0.012
    diff = {r["station"]: r for r in csv_rows(out / "profile_diff.csv")}
    assert list(diff) == ["No.0", "No.1", "No.2", "No.2+10", "전체"] and all(r["run"] == "ODX_A" for r in diff.values())
    assert abs(float(diff["No.1"]["mean_m"]) - 0.024) < 0.004 and int(diff["전체"]["bins"]) > 1500
    # 도면: 점군마다 지반선 레이어, 범례, 실측점
    doc = ezdxf.readfile(out / "sections_compare.dxf")
    kinds = {}
    for entity in doc.modelspace():
        kinds.setdefault((entity.dxftype(), entity.dxf.layer), []).append(entity)
    assert len(kinds[("POLYLINE", "KPG_GROUND_PIX4D")]) == 4 and len(kinds[("POLYLINE", "KPG_GROUND_ODX_A")]) == 4
    assert doc.layers.get("KPG_GROUND_PIX4D").color == 3 and doc.layers.get("KPG_GROUND_ODX_A").color == 4
    assert [e.dxf.text for e in kinds[("TEXT", "KPG_GROUND_ODX_A")]] == ["ODX_A"]
    assert len(kinds[("CIRCLE", "KPG_MEASURED")]) == 21 and ("TEXT", "KPG_MEASURED_TEXT") not in kinds
    assert ("POINT", "KPG_POINTS") not in kinds

    # 다른 간격으로 뽑은 실행, 다른 실측 자료를 쓴 실행은 비교하지 않는다.
    job.cfg["sections"]["interval_m"] = 25
    other = job.run()
    out = compare(job, ("PIX4D", first), ("ODX_A", other), ok=False)
    assert "sections_differ" in (out / "diagnostics.csv").read_text(encoding="utf-8")
    job.cfg["sections"]["interval_m"] = 20
    write_measured(job, shift=0.01)
    other = job.run()
    out = compare(job, ("PIX4D", first), ("ODX_A", other), ok=False)
    assert "measured_differ" in (out / "diagnostics.csv").read_text(encoding="utf-8")
    # 점명과 높이는 같고 위치만 다른 실측 파일(동쪽으로 20 cm)도 다른 자료다.
    write_measured(job)
    lines = (job.base / "실측.csv").read_text(encoding="utf-8").splitlines()
    moved = [",".join([name, x, f"{float(y) + 0.2:.3f}", h]) for name, x, y, h in (line.split(",") for line in lines[1:])]
    (job.base / "실측.csv").write_text("\n".join(lines[:1] + moved) + "\n", encoding="utf-8")
    other = job.run()
    out = compare(job, ("PIX4D", first), ("ODX_A", other), ok=False)
    assert "measured_differ" in (out / "diagnostics.csv").read_text(encoding="utf-8")
    # 실측 대조가 없는 실행은 지반선만 비교한다.
    del job.cfg["measured"]
    other = job.run()
    out = compare(job, ("A", other), ("B", second), ("C", first))
    summary = {r["run"]: r for r in csv_rows(out / "compare_summary.csv")}
    assert summary["A"]["measured_points"] == "" and summary["B"]["measured_points"] == "21"
    assert "measured_missing" in (out / "diagnostics.csv").read_text(encoding="utf-8")
    assert {r["run"] for r in csv_rows(out / "profile_diff.csv")} == {"B", "C"}


def test_compare_sections_rejects_bad_arguments(job, capsys):
    out = job.run()
    path = job.base / "설정.yaml"
    for runs in ([f"A={out}"], [f"A={out}", f"a={out}"], [f"가={out}", f"B={out}"], [f"A={out}", "B"]):
        assert main(["compare-sections", "--config", str(path), *[x for r in runs for x in ("--run", r)]]) == 2
    assert main(["compare-sections", "--config", str(path)]) == 2
    assert "--run" in capsys.readouterr().err
    empty = job.base.parent / "빈 폴더"
    empty.mkdir()
    failed = compare(job, ("A", out), ("B", empty), ok=False)
    assert "성공한 cross-sections 실행 폴더가 아닙니다" in (failed / "diagnostics.csv").read_text(encoding="utf-8")


def test_demo_data_runs_through_all_section_commands(tmp_path, capsys):
    pytest.importorskip("laspy")
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("make_demo", Path(__file__).resolve().parents[1] / "examples" / "make_demo.py")
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    base = tmp_path / "KPG 연습"
    demo.main(base, density=400)
    with pytest.raises(SystemExit):
        demo.main(base)                                   # 비어 있지 않은 폴더에는 쓰지 않는다
    runs = []
    for name in ("가", "나"):
        assert main(["cross-sections", "--config", str(base / f"설정_{name}.yaml")]) == 0
        runs.append(sorted((base / "결과" / "cross-sections").iterdir())[-1])
    assert main(["compare-sections", "--config", str(base / "설정_가.yaml"),
                 "--run", f"PIX4D={runs[0]}", "--run", f"ODX={runs[1]}"]) == 0
    out = sorted((base / "결과" / "compare-sections").iterdir())[-1]
    summary = {r["run"]: r for r in csv_rows(out / "compare_summary.csv")}
    # '나'는 모서리가 12 cm 폭으로 뭉개지고 잡음이 2 cm라, 꺾임선 위의 실측점 일부는 면이 안 잡혀 대조에서 빠진다.
    assert int(summary["PIX4D"]["measured_points"]) >= 85 and int(summary["PIX4D"]["steps"]) >= 24
    # '나' 점군은 측구 바닥이 6 cm 얕게 만들어져 있어 단차 차이가 훨씬 크게 나온다.
    assert float(summary["PIX4D"]["rmse_step_diff_m"]) < 0.02 < float(summary["ODX"]["rmse_step_diff_m"])
    assert abs(float(summary["PIX4D"]["mean_dh_m"]) - 0.01) < 0.005
