"""횡단 기능 연습용 자료를 만든다. 실제 점군이 없어도 cross-sections와 compare-sections를 돌려 볼 수 있다.

    python examples/make_demo.py D:\\KPG_연습

지정한 폴더(비어 있어야 한다)에 다음을 만든다.
    점군_가.laz    현장 좌표계(EPSG:5187) 점군. PIX4Dmatic 결과를 흉내 낸 것
    점군_나.laz    WGS84 UTM 52N(EPSG:32652) 점군, 지면 분류(2)와 식생(5) 포함. ODX 결과를 흉내 낸 것
    중심선.csv     X=북, Y=동
    중심선.dxf     같은 중심선을 ZWCAD에서 그린 것처럼 만든 도면(레이어 centerline에 폴리선, 레이어 횡단선에 직선 2개)
    실측횡단.csv   점명, X, Y, H (CP949로 저장. GPS 측량기에서 내보낸 좌표 파일을 흉내 낸 것)
    설정_가.yaml, 설정_나.yaml
    설정_도면.yaml  '가' 점군에 중심선.dxf를 쓰는 설정. 측점을 No.36+13.4에서 시작하고, 그린 횡단선 2개를 더 낸다

지형은 폭 7 m 차도(편경사 2%), 높이 0.20 m 경계석, 보도, 깊이 0.63 m 측구, 1:1.5 법면이다.
'나' 점군은 모서리가 더 뭉개지고 측구 바닥이 6 cm 얕게 나온 것으로 만들어, 비교표에서 차이가 보이게 했다.
"""
from pathlib import Path
import sys

import ezdxf
import laspy
import numpy as np
from pyproj import CRS, Transformer
import yaml

E0, N0 = 206800.0, 293000.0          # 중심선 시작점 (EPSG:5187, 부산 부근)
LENGTH = 100.0
AZIMUTH = np.radians(30.0)           # 진행 방향(북에서 시계 방향)
MEASURED_OFFSETS = (-9.5, -6.02, -5.98, -5.75, -5.52, -5.48, -3.52, -3.48, 0.0, 3.48, 3.52, 5.48, 5.52, 5.75, 5.98, 6.02, 9.5)


def height(offset, station):
    """설계 횡단. offset은 중심선에서 오른쪽(+)·왼쪽(-) 거리, station은 측점 거리(m)."""
    a = np.abs(offset)
    h = np.where(a <= 3.5, -0.02 * a, 0.0)                       # 차도
    h = np.where((a > 3.5) & (a <= 5.5), 0.13, h)                # 경계석 위 보도 (단차 0.20)
    h = np.where((a > 5.5) & (a <= 6.0), -0.50, h)               # 측구 바닥
    h = np.where(a > 6.0, 0.13 + (a - 6.0) / 1.5, h)             # 법면
    return 50.0 + 0.01 * station + h                             # 종단 1%


def position(offset, station):
    east = E0 + station * np.sin(AZIMUTH) + offset * np.cos(AZIMUTH)
    north = N0 + station * np.cos(AZIMUTH) - offset * np.sin(AZIMUTH)
    return east, north


def write_laz(path, epsg, east, north, up, classes):
    header = laspy.LasHeader(point_format=3, version="1.2")
    header.offsets = [float(np.floor(east.min())), float(np.floor(north.min())), 0.0]
    header.scales = [0.001, 0.001, 0.001]
    header.add_crs(CRS.from_epsg(epsg))
    las = laspy.LasData(header)
    las.x, las.y, las.z = east, north, up
    las.classification = classes
    las.write(path)


def main(target, density=800):
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    if any(target.iterdir()):
        raise SystemExit(f"빈 폴더를 지정하세요: {target}")
    rng = np.random.default_rng(20261204)
    count = int(density * 24 * (LENGTH + 4))

    # 가: 모서리 5 cm 뭉개짐, 잡음 1 cm, 전체 +1 cm
    offset, station = rng.uniform(-12, 12, count), rng.uniform(-2, LENGTH + 2, count)
    up = (height(offset - 0.025, station) + height(offset + 0.025, station)) / 2 + 0.01 + rng.normal(0, 0.01, count)
    east, north = position(offset, station)
    write_laz(target / "점군_가.laz", 5187, east, north, up, np.full(count, 2, dtype=np.uint8))

    # 나: 모서리 12 cm 뭉개짐, 잡음 2 cm, 측구 바닥 6 cm 얕음, 전체 -1.5 cm, 점 4개 중 1개는 식생(지면 위 0.3~2 m)
    offset, station = rng.uniform(-12, 12, count), rng.uniform(-2, LENGTH + 2, count)
    up = sum(height(offset + d, station) for d in np.linspace(-0.06, 0.06, 7)) / 7
    up += 0.06 * ((np.abs(offset) > 5.5) & (np.abs(offset) <= 6.0)) - 0.015 + rng.normal(0, 0.02, count)
    classes = np.full(count, 2, dtype=np.uint8)
    plants = (rng.random(count) < 0.25) & (np.abs(offset) > 6.0)
    classes[plants] = 5
    up[plants] += rng.uniform(0.3, 2.0, int(plants.sum()))
    east, north = position(offset, station)
    east, north = Transformer.from_crs("EPSG:5187", "EPSG:32652", always_xy=True).transform(east, north)
    write_laz(target / "점군_나.laz", 32652, east, north, up, classes)

    ends = [position(0.0, s) for s in (0.0, LENGTH)]
    (target / "중심선.csv").write_text("X,Y\n" + "".join(f"{n:.3f},{e:.3f}\n" for e, n in ends), encoding="utf-8")

    # 도면: 실제 좌표(x=동, y=북, m). 횡단선 하나는 직각, 하나는 중심선과 70도로 만나게 비스듬히 그린다.
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 0
    doc.layers.add("centerline", color=1)
    doc.layers.add("횡단선", color=3)
    space = doc.modelspace()
    space.add_lwpolyline(ends, dxfattribs=dict(layer="centerline"))
    space.add_line(position(-8.0, 53.0), position(11.0, 53.0), dxfattribs=dict(layer="횡단선"))
    skew = 9.0 / np.tan(np.radians(70.0))
    space.add_line(position(-9.0, 73.0 - skew), position(9.0, 73.0 + skew), dxfattribs=dict(layer="횡단선"))
    doc.saveas(target / "중심선.dxf")

    lines = ["점명,X,Y,H"]
    for k, at in enumerate(np.arange(0.0, LENGTH + 1, 20.0)):
        for i, off in enumerate(MEASURED_OFFSETS, 1):
            along = at + rng.uniform(-0.2, 0.2)                  # 횡단선에서 앞뒤로 조금 벗어난 위치
            e, n = position(off, along)
            lines.append(f"횡{k}-{i:02d},{n:.3f},{e:.3f},{float(height(np.array(off), along)) + rng.normal(0, 0.005):.3f}")
    (target / "실측횡단.csv").write_text("\n".join(lines) + "\n", encoding="cp949")

    for name, epsg, classes in (("가", "EPSG:5187", "all"), ("나", "EPSG:32652", [2])):
        cfg = {
            "project": {"output_dir": "결과"},
            "crs": {"horizontal": "EPSG:5187"},
            "pointcloud": {"file": f"점군_{name}.laz", "crs": epsg, "classes": classes},
            "centerline": {"file": "중심선.csv"},
            "sections": {"interval_m": 20, "left_m": 10, "right_m": 10},
            "measured": {"file": "실측횡단.csv"},
        }
        (target / f"설정_{name}.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    cfg = {
        "project": {"output_dir": "결과_도면"},
        "crs": {"horizontal": "EPSG:5187"},
        "pointcloud": {"file": "점군_가.laz", "crs": "EPSG:5187", "classes": "all"},
        "centerline": {"file": "중심선.dxf", "layer": "centerline", "section_layer": "횡단선"},
        "sections": {"start_station_m": "No.36+13.4", "interval_m": 20, "left_m": 10, "right_m": 10},
    }
    (target / "설정_도면.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    print(f"연습용 자료를 만들었습니다: {target}")


if __name__ == "__main__":
    # 한글을 못 쓰는 출력(영문 Windows에서 파일·다른 프로그램으로 넘길 때)에서도 죽지 않게 한다.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
