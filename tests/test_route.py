# DXF 중심선·횡단선 입력, 종단 지반선, 사무실 양식 도면(종단면도·횡단면도).
# 도면은 모두 합성한 것이다. 실제 설계 도면은 저장소에 넣지 않는다.
import math
import os
import re
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest
import yaml

from conftest import csv_rows
from kpg.__main__ import main
from kpg.centerline import Route, arc_points, bulged, flatten, join, station_value
from kpg.config import InputError
from kpg.sheets import Style, draw_profile, draw_section_sheets, height_axis, label_step, station_cells
from test_sections import E0, N0, Job, make_cloud, road_height

ezdxf = pytest.importorskip("ezdxf")
RADIUS = 30.0
ARC_LENGTH = RADIUS * math.pi / 2
CENTER = (E0 + RADIUS, N0 + 20.0)            # 북진 20 m, 오른쪽으로 90도 도는 반지름 30 m 호, 동진 20 m


def plane_height(e, n):
    return 50.0 + 0.02 * (np.asarray(e) - E0) + 0.01 * (np.asarray(n) - N0)


def save(path, build, version="R2018"):
    doc = ezdxf.new(version)
    doc.layers.add("centerline", color=1)
    build(doc.modelspace(), doc)
    doc.saveas(path)


def straight(space, _doc=None, layer="centerline"):
    space.add_lwpolyline([(E0, N0), (E0, N0 + 50.0)], dxfattribs=dict(layer=layer))


def curve_pieces(space, _doc=None):
    """선, 호, 선을 따로 그린 중심선. 파일에는 끝 구간이 먼저, 그것도 거꾸로 그려져 있다."""
    space.add_line((E0, N0), (E0, N0 + 20.0), dxfattribs=dict(layer="centerline"))
    space.add_line((E0 + 50.0, N0 + 50.0), (E0 + 30.0, N0 + 50.0), dxfattribs=dict(layer="centerline"))
    space.add_arc(CENTER, RADIUS, 90, 180, dxfattribs=dict(layer="centerline"))


def on_curve(distance):
    """참값: 시작에서 distance m 간 지점의 (동, 북)과 오른쪽 방향의 방위각(도)."""
    if distance <= 20:
        return (E0, N0 + distance), 90.0
    if distance <= 20 + ARC_LENGTH:
        angle = (distance - 20) / RADIUS
        return (CENTER[0] - RADIUS * math.cos(angle), CENTER[1] + RADIUS * math.sin(angle)), 90.0 + math.degrees(angle)
    return (E0 + 30.0 + distance - 20 - ARC_LENGTH, N0 + 50.0), 180.0


def use_dxf(job, build, **centerline):
    save(job.base / "중심선.dxf", build)
    job.cfg["centerline"] = {"file": "중심선.dxf", "layer": "centerline", **centerline}


def failure(job, **changes):
    saved = yaml.safe_dump(job.cfg, allow_unicode=True)
    for path, value in changes.items():
        group, key = path.split("__")
        job.cfg.setdefault(group, {})[key] = value
    text = (job.run(ok=False) / "diagnostics.csv").read_text(encoding="utf-8-sig")
    job.cfg = yaml.safe_load(saved)
    return text


@pytest.fixture
def job(tmp_path):
    """test_sections와 같은 곧은 도로(북진 50 m, 경계석·측구·법면)."""
    base = tmp_path / "횡단 시험"
    base.mkdir()
    j = Job(base)
    e, n, h = make_cloud(np.random.default_rng(7))
    np.savetxt(base / "점군.txt", np.column_stack([e, n, h]), fmt="%.3f")
    return j


def codes(out):
    return [r["code"] for r in csv_rows(out / "diagnostics.csv")]


@pytest.fixture(scope="module")
def plane_cloud(tmp_path_factory):
    """기울어진 평면 지형(굽은 중심선에서도 어느 위치든 참값을 안다). 한 번만 만들어 여러 검사가 같이 쓴다."""
    rng = np.random.default_rng(21)
    count = 150 * 82 * 82
    e, n = rng.uniform(E0 - 16, E0 + 66, count), rng.uniform(N0 - 16, N0 + 66, count)
    path = tmp_path_factory.mktemp("평면 점군") / "점군.txt"
    np.savetxt(path, np.column_stack([e, n, plane_height(e, n) + rng.normal(0, 0.005, count)]), fmt="%.3f")
    return path


@pytest.fixture
def curve(tmp_path, plane_cloud):
    base = tmp_path / "굽은 길"
    base.mkdir()
    j = Job(base)
    j.cfg["pointcloud"]["file"] = str(plane_cloud)
    j.cfg["sections"] = {"interval_m": 10, "left_m": 8, "right_m": 8, "step_m": 0.2}
    use_dxf(j, curve_pieces)
    return j


# ---- 중심선 ----

def test_dxf_polyline_gives_the_same_sections_as_the_csv(job):
    by_csv = csv_rows(job.run() / "section_summary.csv")

    def build(space, doc):
        doc.layers.add("측점")
        straight(space)
        # 실제 도면처럼 중심선 레이어에 측점 표시 블록과 글자, 점이 섞여 있다. 선이 아닌 것은 쓰지 않는다.
        doc.blocks.new("cen").add_circle((0, 0), 0.3)
        space.add_blockref("cen", (E0, N0 + 20.0), dxfattribs=dict(layer="centerline"))
        space.add_text("NO.1", height=1.5, dxfattribs=dict(layer="centerline")).set_placement((E0 + 3, N0 + 20))
        space.add_point((E0, N0 + 40.0), dxfattribs=dict(layer="centerline"))
        space.add_line((E0 + 7, N0 + 7), (E0 + 7, N0 + 7), dxfattribs=dict(layer="centerline"))       # 점처럼 찍힌 길이 0인 선
        space.add_line((E0 + 300, N0), (E0 + 300, N0 + 99), dxfattribs=dict(layer="측점"))        # 다른 레이어의 선
    use_dxf(job, build, layer="CenterLine")                   # 레이어 이름은 대소문자를 가리지 않는다
    out = job.run()
    assert csv_rows(out / "section_summary.csv") == by_csv
    log = (out / "run_log.txt").read_text(encoding="utf-8")
    assert "선이 아닌 도형은 쓰지 않음: INSERT 1개, POINT 1개, TEXT 1개" in log
    assert "길이가 0이라 쓰지 않음" in log and "조각 1개" in log
    assert f"시작 X(북) {N0:.3f}, Y(동) {E0:.3f} -> 끝 X(북) {N0 + 50:.3f}, Y(동) {E0:.3f}" in log


def test_korean_layer_and_old_style_polyline_with_duplicate_vertices(job):
    def build(space, doc):
        doc.layers.add("도로 중심선")
        # 겹친 꼭짓점(CAD 폴리선에 흔하다)과 높이가 있는 3차원 폴리선
        space.add_polyline3d([(E0, N0, 7.0), (E0, N0, 7.0), (E0, N0 + 20.0, 8.0), (E0, N0 + 50.0, 9.0)], dxfattribs=dict(layer="도로 중심선"))
    use_dxf(job, build, layer="도로 중심선")
    (job.base / "중심선.dxf").rename(job.base / "중심선 최종.DXF")          # 확장자는 대소문자를 가리지 않는다
    job.cfg["centerline"]["file"] = "중심선 최종.DXF"
    summary = csv_rows(job.run() / "section_summary.csv")
    assert [r["station"] for r in summary] == ["No.0", "No.1", "No.2", "No.2+10"]
    assert [r["azimuth_right_deg"] for r in summary] == ["90.0"] * 4


def test_arc_centerline_follows_the_true_circle(curve):
    out = curve.run()
    summary = csv_rows(out / "section_summary.csv")
    total = 40 + ARC_LENGTH
    assert [float(r["station_m"]) for r in summary] == [0, 10, 20, 30, 40, 50, 60, 70, 80, round(total, 3)]
    for row in summary:
        (e, n), azimuth = on_curve(float(row["station_m"]))
        # 호를 꺾은선으로 바꾸며 생기는 차이: 위치 2 mm, 방향 0.06도 안
        assert math.hypot(float(row["center_easting_m"]) - e, float(row["center_northing_m"]) - n) < 0.002, row["station"]
        assert abs(float(row["azimuth_right_deg"]) - azimuth) < 0.06, row["station"]
        assert abs(float(row["center_elevation_m"]) - float(plane_height(e, n))) < 0.005
    # 횡단선 위의 점들도 그 방향으로 놓인다: 호 위 No.2(40 m)의 오른쪽 5 m
    (e, n), azimuth = on_curve(40.0)
    right = min((r for r in csv_rows(out / "section_profile.csv") if r["station"] == "No.2"), key=lambda r: abs(float(r["offset_m"]) - 5))
    off = float(right["offset_m"])
    assert abs(float(right["easting_m"]) - (e + off * math.sin(math.radians(azimuth)))) < 0.006
    assert abs(float(right["northing_m"]) - (n + off * math.cos(math.radians(azimuth)))) < 0.006
    log = (out / "run_log.txt").read_text(encoding="utf-8")
    assert f"조각 3개): 길이 {total:.3f} m" in log
    # 끝 구간이 거꾸로 그려져 있었다. 방향은 파일에 먼저 나온(먼저 그린) 선을 따르고, 어긋난 조각이 있다고 알린다.
    assert codes(out).count("centerline_direction") == 1


@pytest.mark.parametrize("form", ["bulge", "polyline2d", "mirrored_arc", "spline"])
def test_other_ways_of_drawing_the_same_curve(curve, form):
    expected = csv_rows(curve.run() / "section_summary.csv")
    bulge = -math.tan(math.pi / 8)                    # 시계 방향 90도

    def build(space, _doc):
        points = [(E0, N0, 0), (E0, N0 + 20.0, bulge), (E0 + 30.0, N0 + 50.0, 0), (E0 + 50.0, N0 + 50.0, 0)]
        if form == "bulge":
            space.add_lwpolyline(points, format="xyb", dxfattribs=dict(layer="centerline"))
        elif form == "polyline2d":
            space.add_polyline2d(points, format="xyb", dxfattribs=dict(layer="centerline"))
        elif form == "mirrored_arc":
            # 뒤집어 그린 호(돌출 방향 -Z): 도형 좌표계에서는 x가 반대이고 각도도 거울상이다.
            space.add_line((E0, N0), (E0, N0 + 20.0), dxfattribs=dict(layer="centerline"))
            space.add_arc((-CENTER[0], CENTER[1]), RADIUS, 0, 90, dxfattribs=dict(layer="centerline", extrusion=(0, 0, -1)))
            space.add_line((E0 + 30.0, N0 + 50.0), (E0 + 50.0, N0 + 50.0), dxfattribs=dict(layer="centerline"))
        else:
            # 호를 0.5도마다 지나는 스플라인(맞춤점)
            fit = [(E0, N0), (E0, N0 + 10.0)] + [on_curve(20 + RADIUS * math.radians(a))[0] for a in np.arange(0, 90.01, 0.5)]
            space.add_spline(fit + [(E0 + 40.0, N0 + 50.0), (E0 + 50.0, N0 + 50.0)], dxfattribs=dict(layer="centerline"))
    use_dxf(curve, build)
    out = curve.run()
    summary = csv_rows(out / "section_summary.csv")
    assert "centerline_direction" not in codes(out)
    assert [r["station"] for r in summary][:-1] == [r["station"] for r in expected][:-1]
    slack = 0.02 if form == "spline" else 0.002          # 맞춤 스플라인은 호와 조금 다르다
    for a, b in zip(summary[:-1], expected[:-1]):
        assert math.hypot(float(a["center_easting_m"]) - float(b["center_easting_m"]),
                          float(a["center_northing_m"]) - float(b["center_northing_m"])) < slack, a["station"]
        assert abs(float(a["azimuth_right_deg"]) - float(b["azimuth_right_deg"])) < (0.5 if form == "spline" else 0.06)


def test_joining_pieces():
    """CAD에서 분해한 중심선: 조각이 많고, 순서와 방향이 뒤섞이고, 끝점이 조금씩 어긋나 있다."""
    rng = np.random.default_rng(3)
    count = 3000
    points = [(E0 + 0.5 * i, N0 + 30 * math.sin(i / 400)) for i in range(count + 1)]
    order = [0] + list(rng.permutation(np.arange(1, count)))             # 첫 조각(시작 구간)만 제자리, 나머지는 뒤섞음
    pieces = []
    for k in order:
        a, b = points[k], points[k + 1]
        b = (b[0] + rng.uniform(-0.001, 0.001), b[1] + rng.uniform(-0.001, 0.001))      # 끝점이 1 mm쯤 어긋남
        pieces.append(("LINE", f"{k:X}", [b, a] if k % 3 == 1 else [a, b]))
    vertices, against = join(pieces, "centerline")
    assert len(vertices) == count + 1 and against == count // 3
    assert max(math.hypot(v[0] - p[0], v[1] - p[1]) for v, p in zip(vertices, points)) < 0.002
    # 첫 조각을 거꾸로 그렸으면 전체 방향이 그쪽을 따른다.
    pieces[0] = ("LINE", "0", pieces[0][2][::-1])
    vertices, against = join(pieces, "centerline")
    assert vertices[0] == pytest.approx(points[-1], abs=0.002) and against == count - count // 3 - 1
    # 방향이 없는 호가 먼저 나와도 방향은 처음 나온 선을 따른다.
    arc = ("ARC", "A", [(E0 + 2, N0), (E0 + 1, N0 + 0.2), (E0, N0)])
    line = ("LINE", "B", [(E0 + 2, N0), (E0 + 9, N0)])
    assert join([arc, line], "c")[0][0] == (E0, N0) and join([arc, ("LINE", "B", line[2][::-1])], "c")[0][0] == (E0 + 9, N0)

    def two(gap):
        return [("LINE", "1", [(E0, N0), (E0, N0 + 10.0)]), ("LINE", "2", [(E0, N0 + 10.0 + gap), (E0, N0 + 20.0)])]
    assert len(join(two(0.0045), "c")[0]) == 3                            # 끝점이 5 mm 안이면 잇는다
    with pytest.raises(InputError, match="이어지지 않은 선이 2개"):
        join(two(0.0055), "c")
    # 이음매에 낀 2 mm 토막: 갈림길로 보지 않고 가까운 끝끼리 이어 하나의 선으로 만든다.
    stub = [("LINE", "1", [(E0, N0), (E0, N0 + 10.0)]), ("LINE", "2", [(E0, N0 + 10.0), (E0, N0 + 10.002)]),
            ("LINE", "3", [(E0, N0 + 10.002), (E0, N0 + 20.0)])]
    vertices, against = join(stub, "c")
    assert [v[1] - N0 for v in vertices] == pytest.approx([0, 10, 10.002, 20]) and against == 0
    # 같은 자리에서 세 선이 만나면 갈림길이다(어느 쪽이 중심선인지 고르지 않는다).
    fork = two(0.0) + [("LINE", "3", [(E0, N0 + 10.0), (E0 + 5.0, N0 + 15.0)])]
    with pytest.raises(InputError, match=r"X\(북\) 293010.000, Y\(동\) 206800.000에서 세 갈래"):
        join(fork, "c")
    # 끝점이 어긋난 갈림길: 서로 가장 가까운 끝끼리만 잇고, 남은 선은 이어지지 않은 선으로 알린다(한 조각을 두 번 쓰지 않는다).
    loose = [two(0.003)[0], two(0.003)[1], ("LINE", "3", [(E0, N0 + 10.0052), (E0 + 5.0, N0 + 15.0)])]
    with pytest.raises(InputError, match=r"이어지지 않은 선이 2개 있습니다: .*길이 10.00 m\] .*길이 17.07 m\]"):
        join(loose, "c")
    # 방향은 이어진 순서가 아니라 파일에 먼저 나온 조각을 따른다: 가운데 구간을 먼저, 양쪽 구간을 거꾸로 그린 경우
    middle = [("LINE", "1", [(E0, N0 + 10.0), (E0, N0 + 20.0)]), ("LINE", "2", [(E0, N0 + 10.0), (E0, N0)]),
              ("LINE", "3", [(E0, N0 + 30.0), (E0, N0 + 20.0)])]
    vertices, against = join(middle, "c")
    assert vertices[0] == (E0, N0) and vertices[-1] == (E0, N0 + 30.0) and against == 2


def test_reverse_turns_the_stations_around(curve):
    curve.cfg["centerline"]["reverse"] = True
    out = curve.run()
    first = csv_rows(out / "section_summary.csv")[0]
    assert (float(first["center_easting_m"]), float(first["center_northing_m"])) == (E0 + 50.0, N0 + 50.0)
    assert first["azimuth_right_deg"] == "0.0"                                    # 서쪽으로 가면 오른쪽은 북쪽
    assert f"시작 X(북) {N0 + 50:.3f}, Y(동) {E0 + 50:.3f} -> 끝" in (out / "run_log.txt").read_text(encoding="utf-8")


def test_geometry_helpers():
    # 반원: 꼭짓점 (0,0) -> (2,0), bulge 1이면 반시계 반원이라 아래(y<0)로 돈다
    half = bulged([(0.0, 0.0, 1.0), (2.0, 0.0, 0.0)])
    assert half[0] == (0.0, 0.0) and half[-1] == (2.0, 0.0)
    assert all(abs(math.hypot(x - 1, y) - 1) < 1e-9 for x, y in half) and min(y for _, y in half) == pytest.approx(-1, abs=1e-6)
    assert max(y for _, y in bulged([(0.0, 0.0, -1.0), (2.0, 0.0, 0.0)])) == pytest.approx(1, abs=1e-6)
    # 호를 나눈 조각은 벌어짐 1 mm, 각 0.1도를 넘지 않는다
    for radius in (0.5, 30.0, 5000.0):
        points = arc_points((0.0, 0.0), radius, 0.3, 1.0)
        step = 1.0 / (len(points) - 1)
        assert radius * (1 - math.cos(step / 2)) <= 0.001 + 1e-12 and step <= math.radians(0.1) + 1e-12
        assert points[0] == pytest.approx((radius * math.cos(0.3), radius * math.sin(0.3)))
        assert points[-1] == pytest.approx((radius * math.cos(1.3), radius * math.sin(1.3)))
    # 조절점이 몇 개뿐인 스플라인(구간 하나가 수십 m)도 곡선에서 1 mm 넘게 벗어나지 않게 나눈다
    spline = ezdxf.new().modelspace().add_open_spline([(0, 0, 0), (0, 30, 0), (20, 50, 0), (50, 50, 0)])
    drawn = flatten(spline)
    assert drawn[0] == pytest.approx((0, 0)) and drawn[-1] == pytest.approx((50, 50))
    for point in spline.construction_tool().points(np.linspace(0, spline.construction_tool().max_t, 2001)):
        gap = min(abs((b[0] - a[0]) * (point.y - a[1]) - (b[1] - a[1]) * (point.x - a[0])) / math.hypot(b[0] - a[0], b[1] - a[1])
                  for a, b in zip(drawn, drawn[1:]) if min(a[0], b[0]) - 0.01 <= point.x <= max(a[0], b[0]) + 0.01
                  and min(a[1], b[1]) - 0.01 <= point.y <= max(a[1], b[1]) + 0.01)
        assert gap < 0.001
    route = Route([(0.0, 0.0), (0.0, 10.0), (10.0, 10.0)])
    assert route.total == 20 and route.locate(4.0, "") == ((0.0, 4.0), (0.0, 1.0))
    center, tangent = route.locate(10.0005, "")                    # 꼭짓점 위(허용차 안)는 이등분 방향
    assert center == (0.0, 10.0) and tangent == pytest.approx((math.sqrt(0.5), math.sqrt(0.5)))
    assert route.locate(25.0, "")[0] == (10.0, 10.0)
    with pytest.raises(InputError, match="되돌아갑니다"):
        Route([(0.0, 0.0), (0.0, 10.0), (0.0, 5.0)]).locate(10.0, "측점 10 m")


def test_station_notation():
    assert station_value("No.36+13.4", 20, "") == pytest.approx(733.4)
    assert station_value(" no 37 ", 20, "") == 740 and station_value("NO.3 + 7.25", 20, "") == pytest.approx(67.25)
    assert station_value("12.5", 20, "") == 12.5 and station_value(40, 20, "") == 40
    assert station_value("No.3+50", 100, "") == 350 and station_cells(350.0, 100) == "+50.00"       # 측점 번호 간격이 20 m가 아닌 현장
    for bad in ("No.36+20", "No.36+", "36+13.4", "측점3", "No.-1"):
        with pytest.raises(InputError):
            station_value(bad, 20, "start")
    assert [station_cells(s, 20) for s in (733.4, 740.0, 996.2)] == ["+13.40", "No 37", "+16.20"]
    # 높이 눈금 글자 간격: 받은 도면(1:600, 높이 2배)에서는 10 m
    assert label_step(2, 1) == 10 and label_step(5, 1) == 5 and label_step(10, 1) == 2 and label_step(1, 1) == 20
    assert label_step(2, 2) == 20
    # 받은 종단면도: 지반고 4.70~8.20 m에 기준고 -10 m, 맨 위 20 m
    assert height_axis(4.70, 8.20, 2, 1) == (-10, 20, 10) and height_axis(50.0, 50.5, 2, 1) == (40, 70, 10)
    assert height_axis(49.99, 50.5, 2, 1)[0] == 30 and height_axis(4.70, 8.20, 2, 1, 2.5) == (2.5, 22.5, 10)
    assert height_axis(4.70, 8.20, 10, 1) == (2, 12, 2) and height_axis(4.70, 8.20, 2, 1, 15)[1] == 25


def test_start_station_in_station_notation(job):
    use_dxf(job, straight)
    job.cfg["sections"].update(start_station_m="No.36+13.4", extra_stations_m=["No.37+5"])
    summary = csv_rows(job.run() / "section_summary.csv")
    assert [(r["station"], r["station_m"]) for r in summary] == [
        ("No.36+13.4", "733.4"), ("No.37", "740.0"), ("No.37+5", "745.0"), ("No.38", "760.0"), ("No.38+20", "783.4")][:4] + [
        ("No.39", "780.0"), ("No.39+3.4", "783.4")]
    assert float(summary[1]["center_northing_m"]) == pytest.approx(N0 + 6.6)
    assert "'+' 뒤의 거리 25 m가" in failure(job, sections__start_station_m="No.36+25")
    assert "유한한 숫자가 필요합니다" in failure(job, sections__start_station_m="시점")
    assert "sections.start_station_m은 0 이상이어야 합니다" in failure(job, sections__start_station_m=-5)


@pytest.mark.parametrize("fault, expected", [
    ("no_layer_key", "centerline.layer: DXF에서 중심선이 있는 레이어 이름을 지정하세요"),
    ("wrong_layer", "'없는레이어'에 선(LINE, ARC, 폴리선, 스플라인)이 없습니다. 모형 공간에서 선이 있는 레이어: centerline(1)"),
    ("two_lines", "서로 이어지지 않은 선이 2개 있습니다"),
    ("closed", "LWPOLYLINE(핸들"),
    ("closed", "닫힌 폴리선입니다"),
    ("closed_2d", "닫힌 폴리선입니다"),
    ("closed_3d", "닫힌 폴리선입니다"),
    ("closed_spline", "닫힌 스플라인입니다"),
    ("outside_bounds", "현장 범위 밖: E=206830.0"),
    ("ring", "닫힌 고리가 있습니다"),
    ("branch", "세 갈래 이상으로 만납니다"),
    ("only_arc", "호(ARC)뿐이라 진행 방향을 알 수 없습니다"),
    ("sheet_coordinates", "현장 좌표계 EPSG:5187를 쓰는 지역 밖입니다"),
    ("millimetres", "현장 좌표계 EPSG:5187를 쓰는 지역 밖입니다"),
    ("far_east", "현장 좌표계 EPSG:5187를 쓰는 지역 밖입니다"),
    ("far_south", "현장 좌표계 EPSG:5187를 쓰는 지역 밖입니다"),
    ("in_block", "블록 안의 선은 읽지 않으니 분해하세요"),
    ("mesh", "선으로 읽을 수 없는 도형입니다"),
    ("not_dxf", "DXF를 읽지 못했습니다"),
    ("dwg", "DWG는 읽지 못합니다"),
    ("csv_with_layer", "centerline.layer는 중심선 파일이 DXF일 때만 씁니다"),
    ("csv_with_section_layer", "centerline.section_layer는 중심선 파일이 DXF일 때만 씁니다"),
    ("csv_with_reverse", "centerline.reverse는 중심선 파일이 DXF일 때만 씁니다"),
    ("bad_reverse", "centerline.reverse: true 또는 false가 필요합니다"),
    ("bad_layer_name", "레이어 이름으로 쓸 수 없습니다"),
])
def test_centerline_that_cannot_be_used_stops_with_the_reason(job, fault, expected):
    layer = dict(layer="centerline")

    def build(space, doc):
        if fault == "two_lines":
            # 받은 납품 도면처럼 같은 중심선이 두 장에 하나씩 있다.
            straight(space)
            space.add_lwpolyline([(E0 + 420.5, N0), (E0 + 420.5, N0 + 50.0)], dxfattribs=layer)
        elif fault == "closed":
            space.add_lwpolyline([(E0, N0), (E0, N0 + 50.0), (E0 + 5, N0 + 20.0)], close=True, dxfattribs=layer)
        elif fault == "closed_2d":
            space.add_polyline2d([(E0, N0), (E0, N0 + 50.0), (E0 + 5, N0 + 20.0)], close=True, dxfattribs=layer)
        elif fault == "closed_3d":
            space.add_polyline3d([(E0, N0, 1), (E0, N0 + 50.0, 1), (E0 + 5, N0 + 20.0, 1)], close=True, dxfattribs=layer)
        elif fault == "closed_spline":
            spline = space.add_spline(dxfattribs=layer)
            spline.set_closed([(E0, N0, 0), (E0, N0 + 50.0, 0), (E0 + 5, N0 + 20.0, 0), (E0 + 5, N0 + 5.0, 0)])
        elif fault == "outside_bounds":
            # 시작·가운데·끝이 아닌 꼭짓점 하나만 현장 범위(bounds_check)를 벗어난 선
            space.add_lwpolyline([(E0, N0), (E0 + 30.0, N0 + 10.0), (E0, N0 + 20.0), (E0, N0 + 35.0), (E0, N0 + 50.0)], dxfattribs=layer)
        elif fault == "ring":
            for a, b in (((0, 0), (0, 50)), ((0, 50), (20, 20)), ((20, 20), (0, 0))):
                space.add_line((E0 + a[0], N0 + a[1]), (E0 + b[0], N0 + b[1]), dxfattribs=layer)
        elif fault == "branch":
            space.add_line((E0, N0), (E0, N0 + 25.0), dxfattribs=layer)
            space.add_line((E0, N0 + 25.0), (E0, N0 + 50.0), dxfattribs=layer)
            space.add_line((E0, N0 + 25.0), (E0 + 9, N0 + 30.0), dxfattribs=layer)
        elif fault == "only_arc":
            space.add_arc(CENTER, RADIUS, 90, 180, dxfattribs=layer)
        elif fault == "sheet_coordinates":
            space.add_lwpolyline([(920.0, 430.0), (1170.0, 400.0)], dxfattribs=layer)          # 도곽 안의 종이 좌표
        elif fault == "millimetres":
            space.add_lwpolyline([(E0 * 1000, N0 * 1000), (E0 * 1000, N0 * 1000 + 50000)], dxfattribs=layer)
        elif fault == "far_east":             # 위도는 맞고 경도만 벗어난 좌표(다른 원점의 좌표계로 그린 도면)
            space.add_lwpolyline([(E0 + 300000.0, N0), (E0 + 300000.0, N0 + 50.0)], dxfattribs=layer)
        elif fault == "far_south":            # 경도는 맞고 위도만 벗어난 좌표
            space.add_lwpolyline([(E0, N0 - 300000.0), (E0, N0 - 299950.0)], dxfattribs=layer)
        elif fault == "in_block":
            doc.blocks.new("road").add_lwpolyline([(E0, N0), (E0, N0 + 50.0)], dxfattribs=layer)
            space.add_blockref("road", (0, 0), dxfattribs=layer)
        elif fault == "mesh":
            space.add_polymesh((3, 3), dxfattribs=layer)
        else:
            straight(space)
    use_dxf(job, build)
    if fault == "no_layer_key":
        del job.cfg["centerline"]["layer"]
    elif fault == "wrong_layer":
        job.cfg["centerline"]["layer"] = "없는레이어"
    elif fault == "not_dxf":
        (job.base / "중심선.dxf").write_bytes(b"AC1032 this is a DWG renamed to DXF\x00\x01\x02" * 50)
    elif fault == "dwg":
        job.cfg["centerline"]["file"] = "중심선.dwg"
        (job.base / "중심선.dwg").write_bytes(b"AC1032")
    elif fault == "csv_with_layer":
        job.cfg["centerline"]["file"] = "중심선.csv"
    elif fault in ("csv_with_section_layer", "csv_with_reverse"):
        # CSV 중심선에 도면 전용 설정을 쓰면, 조용히 무시하지 않고 멈춘다(뒤집었다고 믿고 결과를 쓰는 일을 막는다)
        job.cfg["centerline"] = {"file": "중심선.csv", **({"reverse": True} if fault == "csv_with_reverse" else {"section_layer": "횡단선"})}
    elif fault == "bad_reverse":
        job.cfg["centerline"]["reverse"] = "yes"
    elif fault == "bad_layer_name":
        job.cfg["centerline"]["layer"] = "center*"
    elif fault == "outside_bounds":
        job.cfg["crs"] = dict(horizontal="EPSG:5187", bounds_check=dict(e_min=E0 - 20, e_max=E0 + 20, n_min=N0 - 20, n_max=N0 + 70))
    text = failure(job)
    assert expected in text, text
    assert "Traceback" not in text and "input_error" in text


@pytest.mark.parametrize("rows, bounds, expected", [
    ([(0, 0), (0, 0.0004), (50, 0)], False, "앞 꼭짓점과 같은 좌표입니다"),
    ([(0, 0)], False, "중심선에는 꼭짓점이 2개 이상 필요합니다"),
    ([(0, 0), (20, 30), (50, 0)], True, "현장 범위 밖: E=206830.0"),
    ([(430.0 - N0, 920.0 - E0), (400.0 - N0, 1170.0 - E0)], False, "현장 좌표계 EPSG:5187를 쓰는 지역 밖입니다"),
])
def test_csv_centerline_rows_are_checked_like_the_drawing(job, rows, bounds, expected):
    (job.base / "중심선.csv").write_text("X,Y\n" + "".join(f"{N0 + n},{E0 + e}\n" for n, e in rows), encoding="utf-8")
    if bounds:
        job.cfg["crs"] = dict(horizontal="EPSG:5187", bounds_check=dict(e_min=E0 - 20, e_max=E0 + 20, n_min=N0 - 20, n_max=N0 + 70))
    text = failure(job)
    assert expected in text and "Traceback" not in text, text


# ---- 도면에 그린 횡단선 ----

def cross_lines(lines):
    def build(space, doc):
        doc.layers.add("횡단선", color=3)
        straight(space)
        for a, b in lines:
            space.add_line((E0 + a[0], N0 + a[1]), (E0 + b[0], N0 + b[1]), dxfattribs=dict(layer="횡단선"))
    return build


def test_drawn_section_lines_set_place_direction_and_width(job):
    skew = math.tan(math.radians(30))             # 중심선과 60도로 만나는 선(직각에서 30도)
    use_dxf(job, cross_lines([((6.0, 13.0), (-4.0, 13.0)),                       # 오른쪽에서 왼쪽으로 그린 직각 횡단선
                              ((-8.0, 20.0 - 8 * skew), (8.0, 20.0 + 8 * skew)),  # 간격 측점 No.1 자리의 비스듬한 선
                              ((-3.0, 31.25), (9.0, 31.25))]), section_layer="횡단선")
    out = job.run()
    summary = {r["station"]: r for r in csv_rows(out / "section_summary.csv")}
    assert list(summary) == ["No.0", "No.0+13", "No.1", "No.1+11.25", "No.2", "No.2+10"]
    drawn = summary["No.0+13"]
    assert (drawn["left_m"], drawn["right_m"], drawn["azimuth_right_deg"], drawn["note"]) == ("4.0", "6.0", "90.0", "도면의 횡단선")
    assert (summary["No.1+11.25"]["left_m"], summary["No.1+11.25"]["right_m"]) == ("3.0", "9.0")
    assert (summary["No.0"]["left_m"], summary["No.0"]["note"]) == ("10.0", "")
    # 같은 측점에서는 그린 선이 간격 측점을 대신한다. 폭과 방향은 그린 대로다.
    slanted = summary["No.1"]
    assert slanted["note"] == "도면의 횡단선(직각에서 30도)" and slanted["azimuth_right_deg"] == "60.0"
    assert float(slanted["left_m"]) == pytest.approx(8 / math.cos(math.radians(30)), abs=0.001) == float(slanted["right_m"])
    rows = [r for r in csv_rows(out / "section_profile.csv") if r["station"] == "No.1"]
    assert len(rows) > 300
    for r in rows:
        de, dn, off = float(r["easting_m"]) - E0, float(r["northing_m"]) - N0 - 20.0, float(r["offset_m"])
        assert abs(de - off * math.cos(math.radians(30))) < 0.002 and abs(dn - off * math.sin(math.radians(30))) < 0.002
        # 차도와 보도에서는 그 위치의 설계 높이다(꺾임선 근처와, 띠 안에서 높이가 크게 변하는 법면은 뺀다)
        if abs(de) < 5.3 and abs(abs(de) - 3.5) > 0.15:
            assert abs(float(r["elevation_m"]) - float(road_height(np.array(de), 20.0 + dn))) < 0.015, r
    assert "그중 도면에 그린 횡단선 3개" in (out / "run_log.txt").read_text(encoding="utf-8")
    # 평면도의 횡단선도 그린 대로다
    plan = [e for e in ezdxf.readfile(out / "section_plan.dxf").modelspace() if e.dxftype() == "LINE"]
    assert (plan[1].dxf.start.x, plan[1].dxf.start.y, plan[1].dxf.end.x) == pytest.approx((E0 - 4, N0 + 13, E0 + 6), abs=1e-3)


def test_drawn_lines_alone_need_no_interval_or_width(job):
    use_dxf(job, cross_lines([((-5.0, 10.0), (5.0, 10.0)), ((-6.0, 35.0), (7.0, 35.0))]), section_layer="횡단선")
    job.cfg["sections"] = {"include_ends": False}
    out = job.run()
    assert [(r["station"], r["left_m"], r["right_m"]) for r in csv_rows(out / "section_summary.csv")] == [
        ("No.0+10", "5.0", "5.0"), ("No.1+15", "6.0", "7.0")]
    # 끝점 횡단을 같이 내려면 폭이 있어야 한다
    assert "left_m" in failure(job, sections__include_ends=True)
    # 횡단선이 없으면 측점 간격은 여전히 필수다
    del job.cfg["centerline"]["section_layer"]
    assert "필수 설정값이 비었습니다: interval_m" in failure(job)


def test_section_line_through_a_centerline_vertex_is_one_crossing(job):
    def build(space, doc):
        doc.layers.add("횡단선")
        space.add_lwpolyline([(E0, N0), (E0, N0 + 25.0), (E0, N0 + 50.0)], dxfattribs=dict(layer="centerline"))
        space.add_line((E0 - 4.0, N0 + 25.0), (E0 + 5.0, N0 + 25.0), dxfattribs=dict(layer="횡단선"))     # 꼭짓점을 지나는 횡단선
    use_dxf(job, build, section_layer="횡단선")
    job.cfg["sections"] = {"include_ends": False}
    row, = csv_rows(job.run() / "section_summary.csv")
    assert (row["station"], row["left_m"], row["right_m"]) == ("No.1+5", "4.0", "5.0")


@pytest.mark.parametrize("lines, expected", [
    ([((2.0, 10.0), (9.0, 10.0))], "중심선과 만나지 않습니다"),
    ([((0.0, 10.0), (9.0, 10.0))], "중심선의 한쪽에만 그려져 있습니다"),
    ([((-3.0, 5.0), (3.0, 5.0 + 6 / math.tan(math.radians(20)))),], "중심선과 이루는 각이 20.0도입니다"),
    ([((-5.0, 10.0), (5.0, 10.0)), ((-2.0, 10.001), (2.0, 10.001))], "도면의 횡단선 두 개가 같은 측점(No.0+10.001)에서 중심선과 만납니다"),
    ([((5.0, 10.0), (5.0, 10.0))], "길이가 0이라 쓰지 않음"),
])
def test_section_lines_that_cannot_be_used_stop(job, lines, expected):
    use_dxf(job, cross_lines(lines), section_layer="횡단선")
    if "길이가 0" in expected:                     # 점처럼 찍힌 선만 있으면 횡단선이 없는 것이다
        assert "'횡단선'에 선(LINE, ARC, 폴리선, 스플라인)이 없습니다" in failure(job)
        return
    assert expected in failure(job)


def test_bent_or_twice_crossing_section_lines_stop(curve):
    def build(lines):
        def draw(space, doc):
            doc.layers.add("cross")
            curve_pieces(space)
            for points in lines:
                space.add_lwpolyline(points, dxfattribs=dict(layer="cross"))
        return draw
    # 굽은 중심선의 두 직선 구간을 한꺼번에 가로지르는 선
    use_dxf(curve, build([[(E0 - 5, N0 + 5), (E0 + 45, N0 + 55)]]), section_layer="cross")
    assert "중심선과 2번 만납니다" in failure(curve)
    use_dxf(curve, build([[(E0 - 5, N0 + 10), (E0, N0 + 10.5), (E0 + 5, N0 + 10)]]), section_layer="cross")
    assert "직선이 아닙니다(양 끝을 이은 선에서 0.500 m 벗어남)" in failure(curve)
    use_dxf(curve, build([[(E0 - 5, N0 + 10), (E0 + 5, N0 + 10), (E0 - 5, N0 + 10)]]), section_layer="cross")       # 갔다가 되돌아온 선
    assert "양 끝이 같은 위치입니다" in failure(curve)
    assert "centerline.section_layer는 중심선 레이어(centerline.layer)와 달라야 합니다" in failure(curve, centerline__section_layer="CENTERLINE")
    # 중심선의 다른 구간(북진 구간)과 나란한 횡단선: 그 구간과는 만나지 않는 것으로 본다. 동진 구간에서는 오른쪽이 남쪽이다.
    use_dxf(curve, build([[(E0 + 40, N0 + 45), (E0 + 40, N0 + 56)]]), section_layer="cross")
    curve.cfg["sections"] = {"include_ends": False, "step_m": 0.2}
    row, = csv_rows(curve.run() / "section_summary.csv")
    assert (row["left_m"], row["right_m"], row["azimuth_right_deg"]) == ("6.0", "5.0", "180.0")
    assert float(row["station_m"]) == pytest.approx(30 + ARC_LENGTH, abs=0.002)
    # 꼭짓점이 셋이어도 곧으면 받는다. 호 위에서는 그린 방향이 횡단 방향이 된다.
    (e, n), azimuth = on_curve(40.0)
    d = (math.sin(math.radians(azimuth)), math.cos(math.radians(azimuth)))
    use_dxf(curve, build([[(e - 6 * d[0], n - 6 * d[1]), (e, n), (e + 7 * d[0], n + 7 * d[1])]]), section_layer="cross")
    curve.cfg["sections"] = {"include_ends": False, "step_m": 0.2}
    row, = csv_rows(curve.run() / "section_summary.csv")
    assert (row["station"], row["left_m"], row["right_m"]) == ("No.2", "6.0", "7.0")
    assert abs(float(row["station_m"]) - 40.0) < 0.002 and abs(float(row["azimuth_right_deg"]) - azimuth) < 0.01


# ---- 종단 ----

def test_profile_follows_the_centerline(job):
    out = job.run()
    rows = csv_rows(out / "profile.csv")
    assert [r["station_m"] for r in rows] == [f"{float(s):.1f}" for s in range(51)]
    summary = {r["station"]: r for r in csv_rows(out / "section_summary.csv")}
    stations = [r for r in rows if r["station"]]
    assert [r["station"] for r in stations] == ["No.0", "No.1", "No.2", "No.2+10"]
    for r in rows:
        assert abs(float(r["elevation_m"]) - (50.0 + 0.01 * float(r["station_m"]))) < 0.01, r
        assert (float(r["easting_m"]), float(r["northing_m"])) == (E0, N0 + float(r["station_m"]))
        if r["station"]:
            # 횡단이 있는 측점은 횡단면도의 GH와 같은 값이어야 한다
            assert (r["elevation_m"], r["basis"], r["points"]) == (summary[r["station"]]["center_elevation_m"], "횡단 중심", "")
        else:
            assert r["basis"] == "띠 중앙값" and 120 < int(r["points"]) < 280          # 1 m x 0.5 m 띠, 400점/m2
    log = (out / "run_log.txt").read_text(encoding="utf-8")
    assert "종단 지반선 51/51곳(횡단 측점 4곳 포함)" in log
    # 실행 기록의 점 수: 횡단 띠와 종단 띠를 따로 센다
    used, strips = map(int, re.search(r"횡단 띠 안 (\d+)점, 종단 띠 안 (\d+)점", log).groups())
    assert strips == sum(int(r["points"]) for r in rows if not r["station"])
    assert used == sum(int(r["points"]) for r in csv_rows(out / "section_profile.csv"))


def test_profile_strip_settings(job):
    job.cfg["profile"] = {"step_m": 2.5, "half_width_m": 1.0}
    job.cfg["sections"]["start_station_m"] = 733.4
    rows = csv_rows(job.run() / "profile.csv")
    # 띠는 측점 거리의 2.5 m 배수 위치에, 그리고 중심선의 양 끝과 횡단 측점에 놓인다
    assert [r["station_m"] for r in rows][:4] == ["733.4", "735.0", "737.5", "740.0"] and rows[-1]["station_m"] == "783.4"
    strip = rows[1]
    assert 1700 < int(strip["points"]) < 2300                                    # 2.5 m x 2 m 띠
    # 차도는 중심에서 좌우로 2% 내려간다. 넓은 띠의 중앙값은 그만큼(폭 1 m의 절반 x 2%) 낮다.
    assert float(strip["elevation_m"]) == pytest.approx(50.0 + 0.01 * 1.6 - 0.01, abs=0.004)
    # 끝점 횡단을 내지 않아도 종단은 중심선의 처음부터 끝까지다(양 끝에 띠를 둔다)
    job.cfg["sections"]["include_ends"] = False
    rows = csv_rows(job.run() / "profile.csv")
    assert [(r["station_m"], r["basis"]) for r in (rows[0], rows[-1])] == [("733.4", "띠 중앙값"), ("783.4", "띠 중앙값")]
    assert rows[0]["elevation_m"] and rows[-1]["elevation_m"]
    # 띠 간격이 끊는 기준(max_gap_m)보다 넓어도, 빈 곳이 없으면 지반선을 끊지 않는다
    job.cfg["profile"] = {"step_m": 10, "max_gap_m": 5}
    out = job.run()
    ground, = [e for e in ezdxf.readfile(out / "profile.dxf").modelspace() if e.dxftype() == "LWPOLYLINE" and e.dxf.layer == "지반"]
    assert len(ground.get_points("xy")) == len(csv_rows(out / "profile.csv")) == 7
    job.cfg["profile"] = {"step_m": 2.5, "half_width_m": 1.0}
    assert "profile.step_m: 양수가 필요합니다" in failure(job, profile__step_m=0)
    assert "profile.min_points: 1 이상의 정수" in failure(job, profile__min_points=2.5)
    assert "profile.max_gap_m: 양수가 필요합니다" in failure(job, profile__max_gap_m=-1)
    assert "profile.half_width_m" in failure(job, profile__half_width_m="넓게")


def test_profile_breaks_where_the_cloud_has_no_points(job):
    e, n, h = make_cloud(np.random.default_rng(5))
    hole = (n - N0 > 21.6) & (n - N0 < 38.4)
    np.savetxt(job.base / "점군.txt", np.column_stack([e, n, h])[~hole], fmt="%.3f")
    job.cfg["sections"]["interval_m"] = 50
    out = job.run()
    rows = csv_rows(out / "profile.csv")
    empty = [float(r["station_m"]) for r in rows if r["elevation_m"] == ""]
    assert empty == [float(s) for s in range(23, 38)] and all(rows[int(s)]["points"] == "0" for s in empty)
    assert "profile_coverage" in codes(out)                         # 51곳 중 36곳
    ground = [e for e in ezdxf.readfile(out / "profile.dxf").modelspace() if e.dxftype() == "LWPOLYLINE" and e.dxf.layer == "지반"]
    spans = sorted((round(p.get_points("xy")[0][0] - 39, 1), round(p.get_points("xy")[-1][0] - 39, 1)) for p in ground)
    assert spans == [(0.0, 22.0), (38.0, 50.0)]
    # 끊는 기준(빈 구간의 길이)을 넓히면 이어 그린다
    job.cfg["profile"] = {"max_gap_m": 16}
    ground = [e for e in ezdxf.readfile(job.run() / "profile.dxf").modelspace() if e.dxftype() == "LWPOLYLINE" and e.dxf.layer == "지반"]
    assert len(ground) == 1
    # 띠에 필요한 점 수를 못 채우면 그 위치는 비운다. 횡단 측점의 값은 남는다.
    job.cfg["profile"] = {"min_points": 100000}
    out = job.run()
    assert [r["station"] for r in csv_rows(out / "profile.csv") if r["elevation_m"]] == ["No.0", "No.2+10"]
    assert "profile_coverage" in codes(out)


def test_strip_with_too_few_points_and_drawn_line_without_points(job):
    e, n, h = make_cloud(np.random.default_rng(5))
    strip = (np.abs(n - N0 - 31.0) <= 0.51) & (np.abs(e - E0) <= 0.26)        # 측점 31 m의 종단 띠(mm 반올림 여유 포함)
    hole = (n - N0 > 34.0) & (n - N0 < 38.0)                                    # 점이 없는 구간
    cloud = np.column_stack([e, n, h])[~strip & ~hole]
    two = [(E0 + 0.1, N0 + 31.1, 50.31), (E0 - 0.1, N0 + 30.9, 50.31)]
    np.savetxt(job.base / "점군.txt", np.vstack([cloud, two]), fmt="%.3f")
    use_dxf(job, cross_lines([((-5.0, 36.0), (5.0, 36.0))]), section_layer="횡단선")       # 점이 없는 곳에 그린 횡단선
    out = job.run()
    rows = {r["station_m"]: r for r in csv_rows(out / "profile.csv")}
    assert (rows["31.0"]["elevation_m"], rows["31.0"]["points"]) == ("", "2")              # 기본은 3점 이상
    summary = {r["station"]: r for r in csv_rows(out / "section_summary.csv")}
    assert summary["No.1+16"]["note"] == "도면의 횡단선; 점 없음" and summary["No.1"]["note"] == ""
    job.cfg["profile"] = {"min_points": 2}
    rows = {r["station_m"]: r for r in csv_rows(job.run() / "profile.csv")}
    assert (rows["31.0"]["elevation_m"], rows["31.0"]["points"]) == ("50.31", "2")


def test_profile_without_any_height_is_reported(job):
    # 중심선 위에만 점이 없다(좌우 1 m). 횡단은 만들어지지만 종단은 만들 수 없다.
    e, n, h = make_cloud(np.random.default_rng(6))
    np.savetxt(job.base / "점군.txt", np.column_stack([e, n, h])[np.abs(e - E0) > 1.0], fmt="%.3f")
    out = job.run()
    assert "profile_empty" in codes(out) and not (out / "profile.dxf").exists()
    assert all(r["elevation_m"] == "" for r in csv_rows(out / "profile.csv"))
    # 횡단면도 양식에서는 지반고를 모르는 횡단의 중심 표시에 GH 대신 EL(지반선 높이의 가운데)을 적는다
    texts = [e.dxf.text for e in ezdxf.readfile(out / "section_sheets.dxf").modelspace() if e.dxftype() == "TEXT"]
    assert sum(t.startswith("EL: ") for t in texts) == 4 and not any(t.startswith("GH") for t in texts)


# ---- 사무실 양식 도면 ----

def entities(path):
    doc = ezdxf.readfile(path)
    kinds = {}
    for entity in doc.modelspace():
        kinds.setdefault((entity.dxftype(), entity.dxf.layer), []).append(entity)
    return doc, kinds


def placed(texts):
    """글자 -> 맞춤점 (x, y). 가운데·오른쪽 맞춤 글자는 align_point가 실제 위치다."""
    return {t.dxf.text: pytest.approx((t.get_placement()[1].x, t.get_placement()[1].y), abs=1e-6) for t in texts}


def test_profile_sheet_layout(job):
    job.cfg["sections"]["start_station_m"] = "No.36+13.4"
    job.cfg["drawing"] = {"profile_datum_m": 40}
    out = job.run()
    doc, kinds = entities(out / "profile.dxf")
    assert doc.dxfversion == "AC1024" and doc.header["$INSUNITS"] == 0
    assert doc.styles.get("KPG").dxf.font == "gulim.ttc"
    assert {name: doc.layers.get(name).dxf.color for name in ("지반", "체인_text", "KPG_표")} == {"지반": 8, "체인_text": 7, "KPG_표": 2}
    rows = {r["station_m"]: float(r["elevation_m"]) for r in csv_rows(out / "profile.csv")}
    # 지반선: 가로는 시작 측점에서 잰 거리 + 39, 세로는 기준고(40 m) 위로 2배 + 78
    ground, = kinds[("LWPOLYLINE", "지반")]
    points = [(p[0], p[1]) for p in ground.get_points("xy")]
    assert points[0][0] == pytest.approx(39.0) and points[-1][0] == pytest.approx(89.0) and ground.dxf.color == 8
    for x, y in points:
        assert y == pytest.approx(78 + 2 * (rows[f"{733.4 + x - 39:.1f}"] - 40), abs=1e-6)
    # 측점마다 지반선에서 기준선까지 세로선
    drops = sorted((e.dxf.start.x, e.dxf.start.y, e.dxf.end.y) for e in kinds[("LINE", "지반")])
    assert [round(d[0] - 39, 1) for d in drops] == [0.0, 6.6, 26.6, 46.6, 50.0]
    assert all(d[2] == 78 and d[1] == pytest.approx(78 + 2 * (rows[f"{733.4 + d[0] - 39:.1f}"] - 40)) for d in drops)
    # 표: 굵은 틀(0,0)~(95,72), 머리 칸막이 x=30, 9 간격 행, 측점마다 눈금
    frame, divider = kinds[("LWPOLYLINE", "KPG_표")]
    assert frame.closed and [tuple(p) for p in frame.get_points("xy")] == [(0, 0), (95, 0), (95, 72), (0, 72)]
    assert frame.dxf.const_width == 0.2 and frame.dxf.color == 3 and [p[0] for p in divider.get_points("xy")] == [30, 30]
    lines = [(e.dxf.start.x, e.dxf.start.y, e.dxf.end.x, e.dxf.end.y) for e in kinds[("LINE", "KPG_표")]]
    assert [l[1] for l in lines if l[0] == 0 and l[2] == 95] == [9, 18, 27, 36, 45, 54, 63]
    assert sum(1 for l in lines if l[0] == l[2] and abs(l[3] - l[1] - 0.6) < 1e-9) == 7 * 5
    assert (39, 78, 89, 78) in lines                                                # 기준선
    texts = kinds[("TEXT", "체인_text")]
    assert all(t.dxf.style == "KPG" and t.dxf.color == 7 for t in texts)
    where = placed(texts)
    # 높이 눈금: 40(기준고)에서 70까지 10 m마다. 글자는 눈금선 0.9 위
    assert [where[f"{level:.2f}"] for level in (50, 60, 70)] == [(10.413, 78.9 + 2 * (level - 40)) for level in (50, 60, 70)]
    rungs = sorted(l[1] for l in lines if (l[0], l[2]) == (11.313, 11.913))
    assert rungs == pytest.approx([78 + 4 * k for k in range(16)])                  # 2 m마다
    assert (11.313, 78, 11.313, 138) in lines and (11.913, 78, 11.913, 138) in lines        # 눈금 자의 두 세로선
    assert sorted(l[1] for l in lines if (l[0], l[2]) == (3.313, 11.313)) == [78, 98, 118, 138]       # 눈금 글자의 밑줄은 10 m마다
    assert sorted(t.dxf.text for t in texts if t.dxf.halign == 2) == ["40.00", "50.00", "60.00", "70.00"]
    # 표의 값: 측점(행 1), 누가거리(행 2), 지반고(행 3). 세로쓰기, 측점 위치에
    upright = [t for t in texts if t.dxf.rotation == 90]
    assert len(upright) == 3 * 5 and all(t.dxf.height == 1.5 for t in upright)
    for station, cell in ((733.4, "+13.40"), (740.0, "No 37"), (783.4, "+3.40")):
        x = 39 + station - 733.4
        column = sorted((t.get_placement()[1].y, t.dxf.text) for t in upright if abs(t.get_placement()[1].x - x) < 1e-6)
        assert [value for _, value in column] == [cell, f"{station:.2f}", f"{rows[f'{station:.1f}']:.2f}"]
        assert [y for y, _ in column] == pytest.approx([9 + 1.13, 18 + 1.13, 27 + 1.13])
    # 머리 글자: 한 자씩 폭 3.84에 맞춰, 첫 자는 4.2에서 끝 자는 21.96에서 시작(받은 도면의 자리)
    heads = {}
    for t in texts:
        if t.dxf.height == 4.8:
            assert t.dxf.halign == 5 and t.dxf.align_point.x - t.dxf.insert.x == pytest.approx(3.84)
            heads.setdefault(round(t.dxf.insert.y, 3), []).append((round(t.dxf.insert.x, 3), t.dxf.text))
    assert ["".join(letter for _, letter in sorted(row)) for _, row in sorted(heads.items())] == [
        "평면선형", "측점", "누가거리", "지반고", "계획고", "절토고", "성토고", "종단선형"]
    assert list(heads) == pytest.approx([2.1 + 9 * k for k in range(8)])
    assert [x for x, _ in sorted(heads[2.1])] == [4.2, 10.12, 16.04, 21.96] and [x for x, _ in sorted(heads[29.1])] == [4.2, 13.08, 21.96]
    assert [x for x, _ in sorted(heads[11.1])] == [4.2, 21.96]


def test_profile_sheet_scale_and_datum(job):
    job.cfg["drawing"] = {"profile_scale": 1200, "vertical_exaggeration": 5, "profile_datum_m": 45}
    out = job.run()
    _, kinds = entities(out / "profile.dxf")
    frame = kinds[("LWPOLYLINE", "KPG_표")][0]
    assert [tuple(p) for p in frame.get_points("xy")] == [(0, 0), (78 + 50 + 12, 0), (140, 144), (0, 144)]
    ground, = kinds[("LWPOLYLINE", "지반")]
    first = ground.get_points("xy")[0]
    assert first[0] == 78 and first[1] == pytest.approx(156 + 5 * (50.0 - 45), abs=0.05)
    assert "종단면도 기준고 45 m" in (out / "run_log.txt").read_text(encoding="utf-8")
    assert "drawing.profile_datum_m 60 m가 가장 낮은 지반고" in failure(job, drawing__profile_datum_m=60)


def test_section_sheets_layout(job):
    out = job.run()
    doc, kinds = entities(out / "section_sheets.dxf")
    assert doc.dxfversion == "AC1024" and doc.header["$INSUNITS"] == 0 and doc.layers.get("KPG_도곽").dxf.plot == 0
    summary = csv_rows(out / "section_summary.csv")
    # 한 장에 3개를 아래에서 위로, 네 번째는 오른쪽 장의 맨 아래
    centers = [(20.967, 6.0), (20.967, 14.0), (20.967, 22.0), (42.05 + 20.967, 6.0)]
    where = placed(kinds[("TEXT", "체인_text")])
    for row, (cx, cy) in zip(summary, centers):
        assert where[row["station"]] == (cx, cy - 0.781)
        assert where[f"GH: {float(row['center_elevation_m']):.2f}"] == (cx, cy - 1.115)
    assert all(t.dxf.height == 0.25 and t.dxf.halign == 1 for t in kinds[("TEXT", "체인_text")])
    marks = sorted((e.dxf.start.x, e.dxf.start.y, e.dxf.end.x, e.dxf.end.y) for e in kinds[("LINE", "체인_text")])
    assert len(marks) == 8 and marks[0] == pytest.approx((20.767, 6.0, 21.167, 6.0)) and marks[1] == pytest.approx((20.767, 14.0, 21.167, 14.0))
    # 지반선은 중심 표시(GH 위치)를 지난다. 높이 과장 없이 중심에서의 거리와 높이 그대로다.
    grounds = kinds[("LWPOLYLINE", "지반")]
    assert len(grounds) == 4 and all(g.dxf.color == 8 for g in grounds)
    for ground, row, (cx, cy) in zip(grounds, summary, centers):
        points = [(p[0] - cx, p[1] - cy + float(row["center_elevation_m"])) for p in ground.get_points("xy")]
        assert points[0][0] < -9.9 and points[-1][0] > 9.9
        # 중심 표시를 정확히 지난다: 중심(거리 0)에 지반고 그대로의 꼭짓점이 있다
        assert sum(1 for x, z in points if abs(x) < 1e-9 and abs(z - float(row["center_elevation_m"])) < 1e-9) == 1
        station = float(row["station_m"])
        assert all(abs(z - float(road_height(np.array(x), station))) < 0.03 for x, z in points
                   if all(abs(abs(x) - edge) > 0.1 for edge in (3.5, 5.5, 6.0)))
    sheets = [[tuple(p) for p in e.get_points("xy")] for e in kinds[("LWPOLYLINE", "KPG_도곽")]]
    assert sheets == [[(0, 0), (42, 0), (42, 29.7), (0, 29.7)], [(42.05, 0), (84.05, 0), (84.05, 29.7), (42.05, 29.7)]]
    assert "sheet_overflow" not in codes(out)


def test_section_sheets_scale_and_overflow(job):
    job.cfg["drawing"] = {"section_scale": 200, "sections_per_sheet": 2, "ground_layer": 1, "text_layer": "글자"}
    out = job.run()
    _, kinds = entities(out / "section_sheets.dxf")
    where = placed(kinds[("TEXT", "글자")])
    assert where["No.0"] == (41.934, 18 - 1.562) and where["No.1"] == (41.934, 42 - 1.562) and where["No.2"] == (84.1 + 41.934, 16.438)
    assert len(kinds[("LWPOLYLINE", "1")]) == 4 and "sheet_overflow" not in codes(out)
    # 한 칸에 들어가지 않는 높이 차와 폭은 알린다(도면은 그대로 만든다)
    job.cfg["drawing"] = {"sections_per_sheet": 12}
    job.cfg["sections"].update(left_m=11, right_m=11)
    out = job.run()
    rows = [r for r in csv_rows(out / "diagnostics.csv") if r["code"] == "sheet_overflow"]
    assert [r["point"] for r in rows] == ["No.0", "No.1", "No.2", "No.2+10"] and "한 칸 2 m에 들어가지 않습니다" in rows[0]["message"]
    job.cfg["drawing"] = {"section_scale": 50}
    rows = [r for r in csv_rows(job.run() / "diagnostics.csv") if r["code"] == "sheet_overflow"]
    assert len(rows) == 4 and "폭(왼쪽 11 m, 오른쪽 11 m)이 한 장 21 m에 들어가지 않습니다" in rows[0]["message"]


def test_sheet_drawing_edge_cases(tmp_path):
    style = Style("R2010", "gulim.ttc", "지반", "체인_text", "KPG_표", "KPG_도곽", 600, 2, None, 100, 3)
    # 종단: 지반고가 없는 측점(20 m)에는 지반고 칸과 세로선이 없고, 점 하나뿐인 구간은 선으로 그리지 않는다
    draw_profile(tmp_path / "종단.dxf", style, 0.0, 40.0, 20, [(0.0, 50.0), (20.0, None), (40.0, 50.4)],
                 [[(0.0, 50.0), (10.0, 50.1)], [(40.0, 50.4)]])
    _, kinds = entities(tmp_path / "종단.dxf")
    ground, = kinds[("LWPOLYLINE", "지반")]
    assert len(ground.get_points("xy")) == 2 and len(kinds[("LINE", "지반")]) == 2
    upright = [t.dxf.text for t in kinds[("TEXT", "체인_text")] if t.dxf.rotation == 90]
    assert sorted(upright) == sorted(["No 0", "0.00", "50.00", "No 1", "20.00", "No 2", "40.00", "50.40"])
    # 횡단: 한 장(1:100에서 폭 42, 중심 20.967)을 왼쪽으로만, 오른쪽으로만 넘는 경우를 따로 본다
    flat = [[(-5.0, 50.0, 1), (5.0, 50.0, 1)]]
    over = draw_section_sheets(tmp_path / "횡단.dxf", style, [
        ("가", 21.0, 5.0, 50.0, flat), ("나", 5.0, 21.0, 50.0, flat), ("다", 5.0, 21.05, 50.0, flat), ("라", 20.9, 21.0, 50.0, flat)])
    assert [name for name, _ in over] == ["가", "다"] and "폭(왼쪽 21 m, 오른쪽 5 m)" in over[0][1]


@pytest.mark.parametrize("version, code", [("R2000", "AC1015"), ("R2004", "AC1018"), ("R2007", "AC1021"), ("R2018", "AC1032")])
def test_sheet_dxf_versions_keep_korean_names(job, version, code):
    job.cfg["drawing"] = {"dxf_version": version, "font": "romans.shx"}
    out = job.run()
    for name in ("profile.dxf", "section_sheets.dxf"):
        doc, kinds = entities(out / name)
        assert doc.dxfversion == code and doc.styles.get("KPG").dxf.font == "romans.shx"
        assert ("LWPOLYLINE", "지반") in kinds and ("TEXT", "체인_text") in kinds
    assert {"지", "반", "고"} <= {t.dxf.text for t in entities(out / "profile.dxf")[1][("TEXT", "체인_text")]}


@pytest.mark.parametrize("key, value, expected", [
    ("dxf_version", "R12", "drawing.dxf_version: R2000, R2004, R2007, R2010, R2013, R2018 중 하나를 지정하세요"),
    ("sections_per_sheet", 0, "drawing.sections_per_sheet: 1~12의 정수가 필요합니다"),
    ("sections_per_sheet", 2.5, "drawing.sections_per_sheet: 1~12의 정수가 필요합니다"),
    ("sections_per_sheet", True, "drawing.sections_per_sheet: 1~12의 정수가 필요합니다"),          # YAML의 true는 1이 아니다
    ("ground_layer", "지반*", "drawing.ground_layer: 레이어 이름으로 쓸 수 없습니다"),
    ("ground_layer", " 지반", "drawing.ground_layer: 레이어 이름으로 쓸 수 없습니다"),         # 앞뒤 빈칸은 CAD가 받지 않는다
    ("table_layer", "표" * 256, "drawing.table_layer: 레이어 이름으로 쓸 수 없습니다"),          # 255자를 넘는 이름
    ("text_layer", "지반", "drawing의 레이어 이름이 겹칩니다"),
    ("text_layer", "kpg_표", "drawing의 레이어 이름이 겹칩니다"),                                  # CAD는 레이어 이름의 대소문자를 가리지 않는다
    ("font", "굴림.ttc", "drawing.font: 글꼴 파일 이름"),
    ("profile_scale", 0, "drawing.profile_scale: 양수가 필요합니다"),
    ("section_scale", -100, "drawing.section_scale: 양수가 필요합니다"),
    ("vertical_exaggeration", "두배", "drawing.vertical_exaggeration"),
    ("profile_datum_m", "낮게", "drawing.profile_datum_m"),
])
def test_bad_drawing_settings_stop_before_the_cloud_is_read(job, key, value, expected):
    job.cfg["drawing"] = {key: value}
    out = job.run(ok=False)
    assert expected in (out / "diagnostics.csv").read_text(encoding="utf-8-sig")
    assert "점군.txt" not in (out / "run_log.txt").read_text(encoding="utf-8").split("[실행 기록]")[1]


def test_console_output_is_cp949_on_a_dxf_run(job):
    use_dxf(job, cross_lines([((-5.0, 13.0), (5.0, 13.0))]), section_layer="횡단선")
    path = job.base / "설정.yaml"
    path.write_text(yaml.safe_dump(job.cfg, allow_unicode=True), encoding="utf-8")
    result = subprocess.run([sys.executable, "-m", "kpg", "cross-sections", "--config", str(path)],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True,
                            env={**os.environ, "PYTHONIOENCODING": "cp949"})
    assert result.returncode == 0, result.stderr
    printed = result.stdout.decode("cp949")
    assert "중심선(DXF 레이어 'centerline'" in printed and "종단 지반선" in printed and "\\u" not in printed
    assert main(["cross-sections", "--config", str(path)]) == 0
