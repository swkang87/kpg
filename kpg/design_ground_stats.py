"""실측 점의 역할을 분리하고 동일 평면 위치에서 지형 표고와 대조한다."""
import csv
from collections import defaultdict
from fractions import Fraction
from io import StringIO
from math import fsum, hypot, sqrt
from statistics import median

import numpy as np
from scipy.spatial import cKDTree
import shapely

from . import tin
from .config import decoded

SURFACES = ("포장", "나지", "초지", "수풀")
COLUMNS = ("id", "e_m", "n_m", "z_m", "role", "zone", "surface", "target_id", "step_id")
INDEPENDENT = ("check", "section")


def survey_points(path):
    if path.stat().st_size > 16 * 1024**2:
        raise ValueError("실측 CSV는 16 MiB까지 읽을 수 있습니다.")
    rows = csv.reader(StringIO(decoded(path)[0], newline=""), strict=True)
    points, names = {}, set()
    pairs = defaultdict(list)
    try:
        header = tuple(next(rows, ()))
        if header not in (COLUMNS, COLUMNS+("observation_id",)):
            raise ValueError("실측 CSV 머리글은 " + ",".join(COLUMNS) + " 순서입니다.")
        for line in rows:
            if not line:
                continue
            if len(points) >= tin.MAX_CHECKS or len(line) != len(header):
                raise ValueError("실측 CSV는 2만 점 이하로, 각 행의 열 개수를 확인하세요.")
            name, e, n, z, role, zone, surface, target, step = line[:len(COLUMNS)]
            uid = tin._identifier(line[-1]) if header != COLUMNS else None
            tin._identifier(name)
            tin._identifier(zone)
            if name.casefold() in names:
                raise ValueError(f"실측 점명이 중복되었습니다. {name}")
            names.add(name.casefold())
            if role not in ("ground", "gcp", "patch", *INDEPENDENT) or surface not in SURFACES:
                raise ValueError(f"{name}의 점 역할과 지표 유형을 확인하세요.")
            if bool(target) != (role == "patch"):
                raise ValueError("보완점에만 대상 절점 target_id가 필요합니다.")
            if target:
                tin._identifier(target)
            if step:
                if role != "section":
                    raise ValueError("단차 쌍은 독립 횡단 실측점으로만 지정하세요.")
                pairs[tin._identifier(step)].append((zone, surface))
            e, n, z = tin._xyz([e, n, z])
            points[name] = dict(id=name, observation_id=uid, source_line=rows.line_num, e_m=e, n_m=n, z_m=z, role=role, zone=zone,
                                surface=surface, target_id=target, step_id=step)
    except csv.Error as exc:
        raise ValueError("실측 CSV의 따옴표와 열 순서를 확인하세요.") from exc
    if any(len(pair) != 2 or pair[0] != pair[1] for pair in pairs.values()):
        raise ValueError("단차는 같은 구역과 지표 유형에서 두 점씩 짝지으세요.")
    if not points:
        raise ValueError("실측 표고 대조점이 없습니다.")
    return points


def _height_difference(vertices, row):
    """높이 기준 대조점에서는 입력 소수로 계산해 임계값과 같은 표고차를 보존한다."""
    def exact(x):
        return Fraction(str(float(x)))

    (x, y, z), (u, v, w), (p, q, h) = [map(exact, vertex) for vertex in vertices]
    dx, dy = exact(row["e_m"])-x, exact(row["n_m"])-y
    det = (u-x)*(q-y) - (v-y)*(p-x)
    if not det:
        raise ValueError("측점 자료의 소수 정밀도로 대조 삼각형을 구별할 수 없습니다.")
    a = (dx*(q-y)-dy*(p-x))/det
    b = (dy*(u-x)-dx*(v-y))/det
    level = z + a*(w-z) + b*(h-z)
    return float(level), float(level-exact(row["z_m"]))


def samples(mesh, nodes, points, stage):
    """제약 TIN의 유효 삼각형만 보간한다. 지면 대조점과 보완점은 원래 절점 위치일 수 있다."""
    ids = {k.casefold() for k in nodes}
    if any(k.casefold() in ids for k in points):
        raise ValueError("실측·검사점과 지형 절점의 식별자를 분리하세요.")
    xy = np.array([(r["e_m"], r["n_m"]) for r in points.values()])
    if np.any(cKDTree(xy).query(xy, k=2)[0][:, 1] <= mesh.tolerance):
        raise ValueError("같은 위치의 실측점을 서로 다른 용도로 중복 사용할 수 없습니다.")
    near = cKDTree(mesh.xyz[:, :2]).query(xy)[0]
    ids = np.flatnonzero(mesh.accepted)
    vertices = mesh.xyz[mesh.triangles[ids]]
    index = shapely.STRtree(shapely.polygons(vertices[:, :, :2]))
    result = []
    for row, point, distance in zip(points.values(), xy, near):
        if row["role"] in INDEPENDENT and distance <= mesh.tolerance and not row.get("pending"):
            raise ValueError(f"{row['id']} 독립 검증점의 위치가 지형 절점과 같습니다.")
        obs = dict(stage=stage, **row, nearest_m=float(distance), status="결측",
                   face=None, faces=[], max_edge_m=None, slope_deg=None, terrain_m=None,
                   delta_m=None, step_error_m=None)
        if row.get("pending"):
            obs.update(purpose="사용 보류", status="재관측 확인 전")
            result.append(obs)
            continue
        faces = index.query(shapely.Point(point), predicate="intersects")
        if len(faces):
            i = int(faces.min())
            j = int(ids[i])
            a, b, c = vertices[i]
            u, v = np.linalg.solve(np.column_stack((b[:2]-a[:2], c[:2]-a[:2])), point-a[:2])
            if not (u >= -1.e-7 and v >= -1.e-7 and u+v <= 1+1.e-7):
                raise ValueError("지형 표고의 보간 위치를 확인하세요.")
            z = float(a[2] + u*(b[2]-a[2]) + v*(c[2]-a[2]))
            dz = z-row["z_m"]
            if row["role"] in ("gcp", "ground"):
                z, dz = _height_difference(vertices[i], row)
            obs.update(face=j+1, faces=sorted(int(ids[f])+1 for f in faces),
                       max_edge_m=float(mesh.longest[j]), slope_deg=float(mesh.slope[j]),
                       terrain_m=z, delta_m=dz, status="절점" if distance <= mesh.tolerance else "보간")
        obs["purpose"] = ("독립 검증" if row["role"] in INDEPENDENT else
                          "보완 전용" if row["role"] == "patch" else "높이 기준 대조")
        result.append(obs)
    return result


def _stats(values):
    if not values:
        return dict(valid=0, median_m=None, mad_m=None, bias_m=None, rmse_m=None, max_abs_m=None)
    mid = median(values)
    return dict(valid=len(values), median_m=mid, mad_m=median(abs(v-mid) for v in values),
                bias_m=fsum(values)/len(values), rmse_m=sqrt(fsum(v*v for v in values)/len(values)),
                max_abs_m=max(map(abs, values)))


def height_checks(rows, policy):
    """전체 중앙값이 상쇄되는 경우를 위해 구역별 편차와 구역 내부 산포도 본다."""
    groups = {r["zone"]: [] for r in rows}
    all_points = [r for r in rows if r["role"] in ("ground", "gcp")]
    for r in all_points:
        groups[r["zone"]].append(r)
    records, blocked, held, medians = [], [], [], []
    limit, gap = policy["block_m"], policy["zone_spread_m"]
    for zone, group in [(None, all_points), *groups.items()]:
        stats = _stats([r["delta_m"] for r in group if r["delta_m"] is not None])
        name = zone or "전체"
        records.append(dict(stage=rows[0]["stage"], zone=zone, targets=len(group), **stats))
        mid = stats["median_m"]
        if mid is not None:
            if zone:
                medians.append(mid)
            if abs(mid) >= limit:
                blocked.append(f"{name} 표고차 중앙값 {mid:+.4f} m의 절댓값이 {limit:g} m 이상")
            elif stats["max_abs_m"] >= limit or stats["mad_m"] >= gap:
                held.append(f"{name} 표고차 이상값 또는 산포 과다")
        if stats["valid"] < policy["min_samples"]:
            held.append(f"{name} 유효 표고 대조점 부족")
    if medians and max(medians)-min(medians) >= gap:
        held.append("구역별 표고차 중앙값 편차 과다")
    return records, blocked, held


def surface_checks(rows, minimum):
    groups = defaultdict(list)
    pairs = defaultdict(list)
    for r in rows:
        if r["role"] not in INDEPENDENT:
            continue
        groups[r["surface"]].append(r)
        if r["step_id"]:
            pairs[r["step_id"]].append(r)
    for pair in pairs.values():
        low, high = sorted(pair, key=lambda r: r["z_m"])
        if low["delta_m"] is not None and high["delta_m"] is not None:
            high["step_error_m"] = high["delta_m"]-low["delta_m"]
    result = []
    for kind in SURFACES:
        group = groups[kind]
        n = len(group)
        stats = _stats([r["delta_m"] for r in group if r["delta_m"] is not None])
        steps = [r["step_error_m"] for r in group if r["step_error_m"] is not None]
        count = sum(bool(r["step_id"]) for r in group)//2
        enough = stats["valid"] >= minimum and count == len(steps)
        result.append(dict(stage=rows[0]["stage"], surface=kind, targets=n, **stats,
                           missing_rate=(n-stats["valid"])/n if n else None,
                           step_pairs=count, valid_steps=len(steps),
                           max_step_abs_m=max(map(abs, steps), default=None),
                           review="수치 검토" if enough else "미검증"))
    return result


def camera_checks(observed, points):
    """사진측량의 독립 검사점 성과가 별도 제공될 때만 수평 위치를 평가한다."""
    checks = {k: v for k, v in points.items() if v["role"] == "check"}
    if not observed.keys() <= checks.keys():
        raise ValueError("별도 사진측량 성과에는 독립 검사점 ID만 지정하세요.")
    rows = []
    for key, point in checks.items():
        de = dn = dz = horizontal = None
        if key in observed:
            e, n, z = observed[key]
            de, dn, dz = e-point["e_m"], n-point["n_m"], z-point["z_m"]
            horizontal = hypot(de, dn)
        rows.append(dict(id=key, de_m=de, dn_m=dn, dz_m=dz, horizontal_m=horizontal))
    return rows, dict(targets=len(checks), **{
        key: _stats([row[key] for row in rows if row[key] is not None])
        for key in ("de_m", "dn_m", "dz_m", "horizontal_m")})
