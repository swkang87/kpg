"""ODX(OpenSfM) 정렬 결과에서 '측량한 것처럼' 쓸 기준점·검사점과 사진 위치 파일을 만든다.
ODX의 입력·출력 형식과 부호를 실제 엔진으로 확인하기 위한 도구다(참값을 알고 있는 입력).

    python make_control.py <정렬한 처리폴더> <출력폴더> [--points 12] [--shift 점명 dE dN dH] [--pixel dx dy]
                           [--geo-height 25] [--min-marks 6] [--site-crs EPSG:5187]

절차와 기대 결과는 같은 폴더의 README.md에 있다. numpy, pyproj가 필요하다.

- 재구성된 점 가운데 고르게 퍼진 것을 골라 그 3차원 좌표를 측량 좌표로 쓴다.
- 마킹 픽셀은 그 점을 각 사진에 투영한 값이다(OpenSfM brown 모델, 픽셀 중심이 정수인 기준).
- 홀수 번째 점은 GCP, 짝수 번째 점은 검사점(CHK-)이다.
- --shift: 그 점의 측량 좌표에 알고 있는 오차를 넣는다(부호 확인용).  --pixel: 모든 마킹을 그만큼 민다(반 픽셀 확인용).
- geo.txt: 사진 EXIF 위치를 KPG make-geo와 같은 형식(이름 E N Z nan nan nan 수평정확도 수직정확도)으로 쓴다.
  --geo-height: 모든 사진 높이에 그만큼 더한다(높이 기준 오류 흉내).
- --min-marks: 점 하나가 찍혀야 하는 최소 사진 수(사진이 몇 장뿐이면 3).
- --site-crs: 주면 KPG 입력용 측량표(survey_site.csv, X=북·Y=동)와 마킹 파일(marks_export.csv, 0.5 px 더한 값)도 쓴다.
"""
import argparse
import json
import math
from pathlib import Path
import sys

import numpy as np
from pyproj import Transformer

for stream in (sys.stdout, sys.stderr):            # 한글을 못 쓰는 출력에서도 죽지 않게
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(errors="backslashreplace")
parser = argparse.ArgumentParser()
parser.add_argument("project", type=Path)
parser.add_argument("target", type=Path)
parser.add_argument("--points", type=int, default=12)
parser.add_argument("--shift", nargs=4, action="append", default=[], metavar=("NAME", "DE", "DN", "DH"))
parser.add_argument("--pixel", nargs=2, type=float, default=(0.0, 0.0))
parser.add_argument("--geo-height", type=float, default=0.0)
parser.add_argument("--min-marks", type=int, default=6)
parser.add_argument("--site-crs", help="주면 KPG 입력용 측량표(survey_site.csv)와 마킹 파일(marks_export.csv)도 쓴다")
args = parser.parse_args()
args.target.mkdir(parents=True, exist_ok=True)
osfm = args.project / "opensfm"
recon = json.loads((osfm / "reconstruction.topocentric.json").read_text())[0]
reference = recon["reference_lla"]

# 지역 좌표(기준점 둘레의 동·북·상) -> 지심 좌표 -> 위경도·타원체고 -> UTM
lat0, lon0 = math.radians(reference["latitude"]), math.radians(reference["longitude"])
to_ecef = Transformer.from_crs("EPSG:4979", "EPSG:4978", always_xy=True)
to_geodetic = Transformer.from_crs("EPSG:4978", "EPSG:4979", always_xy=True)
x0, y0, z0 = to_ecef.transform(reference["longitude"], reference["latitude"], reference["altitude"])
zone = int((reference["longitude"] + 180) // 6) + 1
epsg = (32600 if reference["latitude"] >= 0 else 32700) + zone
to_utm = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)


def to_map(e, n, u):
    dx = -math.sin(lon0) * e - math.sin(lat0) * math.cos(lon0) * n + math.cos(lat0) * math.cos(lon0) * u
    dy = math.cos(lon0) * e - math.sin(lat0) * math.sin(lon0) * n + math.cos(lat0) * math.sin(lon0) * u
    dz = math.cos(lat0) * n + math.sin(lat0) * u
    lon, lat, h = to_geodetic.transform(x0 + dx, y0 + dy, z0 + dz)
    east, north = to_utm.transform(lon, lat)
    return east, north, h


def rotation(vector):
    """회전 벡터(축 x 각) -> 회전 행렬."""
    v = np.asarray(vector, float)
    angle = np.linalg.norm(v)
    if angle < 1e-12:
        return np.eye(3)
    k = v / angle
    cross = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(angle) * cross + (1 - math.cos(angle)) * cross @ cross


def project(shot, camera, point):
    """세계 좌표 점을 픽셀로(맨 위 왼쪽 픽셀의 중심이 0,0). 사진 뒤쪽이면 None."""
    x, y, z = rotation(shot["rotation"]) @ np.asarray(point, float) + np.asarray(shot["translation"], float)
    if z <= 0:
        return None
    xn, yn = x / z, y / z
    r2 = xn * xn + yn * yn
    radial = 1 + camera["k1"] * r2 + camera["k2"] * r2 ** 2 + camera["k3"] * r2 ** 3
    xd = xn * radial + 2 * camera["p1"] * xn * yn + camera["p2"] * (r2 + 2 * xn * xn)
    yd = yn * radial + camera["p1"] * (r2 + 2 * yn * yn) + 2 * camera["p2"] * xn * yn
    u, v = camera["focal_x"] * xd + camera["c_x"], camera["focal_y"] * yd + camera["c_y"]
    width, height = camera["width"], camera["height"]
    size = max(width, height)
    return u * size + (width - 1) / 2, v * size + (height - 1) / 2


def marks_of(point):
    found = []
    for name in sorted(recon["shots"]):
        shot = recon["shots"][name]
        camera = recon["cameras"][shot["camera"]]
        pixel = project(shot, camera, point)
        margin = 0.08 * camera["width"]
        if pixel and margin < pixel[0] < camera["width"] - margin and margin < pixel[1] < camera["height"] - margin:
            found.append((name, *pixel))
    return found


# 여러 사진에 찍힌 점 가운데 서로 멀리 떨어진 것부터 고른다.
rng = np.random.default_rng(20261204)
ids = sorted(recon["points"])
ids = [ids[i] for i in rng.choice(len(ids), size=min(3000, len(ids)), replace=False)]
pool = [(pid, recon["points"][pid]["coordinates"]) for pid in ids]
pool = [(pid, xyz, marks) for pid, xyz in pool for marks in [marks_of(xyz)] if len(marks) >= args.min_marks]
center = np.mean([xyz[:2] for _, xyz, _ in pool], axis=0)
chosen = [min(pool, key=lambda item: math.dist(item[1][:2], center))]
while len(chosen) < args.points:
    chosen.append(max(pool, key=lambda item: min(math.dist(item[1][:2], c[1][:2]) for c in chosen)))

shifts = {name: (float(de), float(dn), float(dh)) for name, de, dn, dh in args.shift}
survey, lines, total = ["점명,X,Y,H,역할,넣은오차_동,넣은오차_북,넣은오차_높이"], [], 0
site, exported = ["점명,구분,X,Y,H"], []
to_site = Transformer.from_crs(f"EPSG:{epsg}", args.site_crs, always_xy=True) if args.site_crs else None
for index, (pid, xyz, marks) in enumerate(chosen, 1):
    role = "GCP" if index % 2 else "CHK"
    name = f"{'CHK-' if role == 'CHK' else ''}P{index:02d}"
    de, dn, dh = shifts.pop(name, (0.0, 0.0, 0.0))
    east, north, h = to_map(*xyz)
    east, north, h = east + de, north + dn, h + dh
    survey.append(f"{name},{north:.3f},{east:.3f},{h:.3f},{role},{de},{dn},{dh}")
    step = max(1, len(marks) // 8)
    if to_site:
        # KPG 입력: 측량표는 현장 좌표계(X=북, Y=동), 점명에 CHK-를 붙이지 않는다(make-gcp가 붙인다).
        site_e, site_n = to_site.transform(east, north)
        site.append(f"P{index:02d},{'검사점' if role == 'CHK' else '기준점'},{site_n:.4f},{site_e:.4f},{h:.4f}")
        # 마킹은 '맨 위 왼쪽 픽셀의 모서리가 0,0'인 프로그램이 내보낸 것처럼 0.5를 더해 둔다.
        exported += [f"{image},P{index:02d},{px + 0.5:.3f},{py + 0.5:.3f},1.0" for image, px, py in marks[::step][:8]]
    for image, px, py in marks[::step][:8]:
        lines.append(f"{east:.3f} {north:.3f} {h:.3f} {px + args.pixel[0]:.3f} {py + args.pixel[1]:.3f} {image} {name}")
        total += 1
if shifts:
    raise SystemExit(f"--shift에 없는 점명: {sorted(shifts)}")
if to_site:
    (args.target / "survey_site.csv").write_text("\n".join(site) + "\n", encoding="utf-8")
    (args.target / "marks_export.csv").write_text("\n".join(exported) + "\n", encoding="utf-8")
(args.target / "survey.csv").write_text("\n".join(survey) + "\n", encoding="utf-8")
(args.target / "gcp_list.txt").write_text(f"EPSG:{epsg}\n" + "\n".join(lines) + "\n", encoding="utf-8")

geo = [f"EPSG:{epsg}"]
for name in sorted(recon["shots"]):
    gps = json.loads((osfm / "exif" / f"{name}.exif").read_text())["gps"]
    east, north = to_utm.transform(gps["longitude"], gps["latitude"])
    geo.append(f"{name} {east:.6f} {north:.6f} {gps['altitude'] + args.geo_height:.6f} nan nan nan 2.000 4.000")
(args.target / "geo.txt").write_text("\n".join(geo) + "\n", encoding="utf-8")
print(f"EPSG:{epsg}, 점 {len(chosen)}개(GCP {(len(chosen) + 1) // 2}, 검사점 {len(chosen) // 2}), 마킹 {total}개, "
      f"geo {len(geo) - 1}장(높이 {args.geo_height:+} m)")
