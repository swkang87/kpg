# cross-sections: 경계석·측구·법면이 있는 합성 도로 점군에서 횡단 지반선을 뽑는다.
import numpy as np
import pytest
import yaml

from conftest import csv_rows
from kpg.__main__ import main
from kpg.sections import interpolate, simplify, split_runs, station_name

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
