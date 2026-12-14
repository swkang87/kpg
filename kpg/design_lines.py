"""평면 DXF 지형선과 측점별 우측 법선의 교점으로 원지반 횡단을 복원한다."""
from bisect import bisect_left, bisect_right
from itertools import pairwise
from math import hypot, isfinite, ulp
from pathlib import Path
from sys import float_info

import ezdxf
import numpy as np
import shapely

from designcore.alignment import Position
from designcore.model import Point


def _positive(value, name):
    if type(value) not in (float, int) or not 0 < value <= float_info.max:
        raise ValueError(f"{name}에 유한한 양수(m)가 필요합니다")
    return float(value)


def _vertices(entity):
    if entity.dxftype() == "LINE":
        if not entity.dxf.hasattr("start") or not entity.dxf.hasattr("end"):
            raise ValueError(f"{entity} 지형선의 시작점 또는 끝점이 없습니다")
        return entity.dxf.start, entity.dxf.end
    if entity.dxftype() == "POLYLINE" and entity.is_3d_polyline:
        if entity.dxf.flags & 6 or any(v.dxf.bulge for v in entity.vertices):
            raise ValueError(f"{entity} 곡선 맞춤이 없는 직선분 지형선을 사용하세요")
        points = list(entity.points())
        if len(points) < 2:
            raise ValueError(f"{entity} 지형선의 정점이 부족합니다")
        if entity.is_closed:
            points.append(points[0])
        return points
    raise ValueError(f"지형선 레이어에는 LINE과 3D POLYLINE만 허용합니다 ({entity})")


def _read(path, layer):
    if path.suffix.casefold() != ".dxf" or path.is_symlink() or not path.is_file():
        raise ValueError("지형선은 일반 DXF 파일을 지정하세요")
    try:
        doc = ezdxf.readfile(path)
    except (OSError, ezdxf.DXFError, ValueError, IndexError, TypeError, ArithmeticError) as exc:
        raise ValueError(f"지형선 DXF를 읽을 수 없습니다 ({path.name})") from exc
    segments = []
    for entity in doc.modelspace():
        if entity.dxf.layer.casefold() != layer.casefold():
            continue
        if entity.dxftype() in ("TEXT", "MTEXT", "POINT"):
            continue
        # Vec3의 근사 동등성 검사로 짧은 선분을 버리지 않는다.
        for a, b in pairwise(map(tuple, _vertices(entity))):
            if a != b:
                segments.append((a, b) if a < b else (b, a))
    if not segments:
        raise ValueError(f"모형 공간의 '{layer}' 레이어에 유효한 지형선이 없습니다")
    xyz = np.asarray(segments)
    if not ulp(float(np.abs(xyz).max())) <= 1.e-6:
        raise ValueError("지형선의 좌표 또는 표고가 유한하지 않거나 정밀도 한계를 넘습니다")
    if not xyz[:, :, 2].any():
        raise ValueError("지형선의 모든 표고가 0입니다. Z가 있는 도면을 확인하세요")
    return xyz


def _intersections(segments, p, left, right, gap, tol):
    """측점을 원점으로 옮긴 후, 우측을 x축과 진행 방향을 y축으로 놓고 y=0에서 자른다."""
    e = segments[:, :, 0] - p.e_m
    n = segments[:, :, 1] - p.n_m
    x = e * p.right_e + n * p.right_n
    y = e * p.tangent_e + n * p.tangent_n
    y[np.abs(y) <= tol] = 0.
    crossed = (y.min(axis=1) <= 0) & (y.max(axis=1) >= 0)
    local = np.stack((x, y, segments[:, :, 2]), axis=2)
    hits, overlaps = [], []
    for (x0, y0, z0), (x1, y1, z1) in local[crossed].tolist():
        if y0 == y1:
            overlaps.append((min(x0, x1), max(x0, x1)))
            continue
        # 측선의 Z를 섞지 않고 지형선 위의 비율로만 표고를 보간한다.
        # 정점 교차는 해당 끝에서 출발해 같은 정점의 좌표와 표고를 그대로 쓴다.
        if abs(y1) < abs(y0):
            x0, y0, z0, x1, y1, z1 = x1, y1, z1, x0, y0, z0
        t = y0 / (y0-y1)
        offset = x0 + t * (x1-x0)
        if not left-gap-tol <= offset <= right+gap+tol:
            continue
        for mark in (left, 0., right):
            if abs(offset - mark) <= tol:
                offset = mark
                break
        hits.append((offset, z0 + t * (z1-z0)))
    return hits, overlaps


def _profile(hits, overlaps, left, right, gap, station, tol):
    # 양단에 딱 맞는 교점이 없을 때만 바깥쪽 최근접 교점을 하나씩 쓴다.
    hits.sort()
    xs = [x for x, _ in hits]
    i = bisect_right(xs, left) - 1
    j = bisect_left(xs, right)
    lower = xs[i] if i >= 0 else left
    upper = xs[j] if j < len(xs) else right
    for start, end in overlaps:
        if start <= upper + tol and end >= lower - tol:
            raise ValueError(f"측점 {station:g} m에서 지형선이 횡단 측선과 겹치거나 수직입니다")

    points = []
    for x, z in hits:
        if x < lower - tol or x > upper + tol:
            continue
        if points and x - points[-1][0] <= tol:
            if abs(z - points[-1][1]) > max(tol, 8*ulp(z)):
                raise ValueError(f"측점 {station:g} m, 횡거리 {x:.6f} m 교점의 표고가 충돌합니다")
            continue
        points.append((x, z))

    # 안쪽으로 잘라내거나 중심을 넣기 전에 실제 관측 간격으로 결측을 가린다.
    if i < 0 or j == len(xs) or any(b[0]-a[0] > gap + tol for a, b in pairwise(points)):
        return ()
    offsets, heights = zip(*points)
    targets = sorted({left, 0., right} | {x for x in offsets if left < x < right})
    levels = np.interp(targets, offsets, heights).tolist()
    return tuple(Point(x, z, "__lines__", 0, k) for k, (x, z) in enumerate(zip(targets, levels), 1))


class LineTerrain:
    """같은 좌표계의 모델 공간 X=동, Y=북, Z=표고를 m로 읽는다. 삽입 단위 변환은 하지 않는다."""

    def __init__(self, path: Path, layer: str, max_gap_m: float):
        if not isinstance(layer, str) or not layer.strip():
            raise ValueError("지형선 레이어를 지정하세요")
        self.max_gap_m = _positive(max_gap_m, "지형선 교점 최대 간격")
        self._xyz = _read(Path(path), layer)
        self._tree = shapely.STRtree(shapely.linestrings(self._xyz[:, :, :2]))

    def _hits(self, position, left_m, right_m):
        """좌우 폭은 양수, 반환 횡거리는 우측이 양수다. 전폭을 덮지 못하면 빈 튜플이다."""
        left, right = -_positive(left_m, "좌측 폭"), _positive(right_m, "우측 폭")
        p = position
        if (not all(isfinite(x) for x in (p.station_m, p.e_m, p.n_m, p.tangent_e, p.tangent_n,
                                          p.right_e, p.right_n))
                or abs(hypot(p.right_e, p.right_n)-1) > 1.e-12
                or abs(p.tangent_n-p.right_e) > 1.e-12 or abs(p.tangent_e+p.right_n) > 1.e-12):
            raise ValueError("측점 좌표와 접선, 우측 단위법선을 확인하세요")

        # 측량 허용오차가 아닌 좌표 표현의 연산 오차만 허용한다.
        tol = 8 * max(map(ulp, (p.e_m, p.n_m, left, right)))
        if tol * 2 >= min(-left, right, self.max_gap_m):
            raise ValueError("측점 좌표의 정밀도에 비해 횡단 폭 또는 교점 간격이 너무 작습니다")

        # 외부 보간점을 찾을 수 있게 최대 간격만큼 연장한 측선으로 공간 색인을 조회한다.
        span = (left-self.max_gap_m, right+self.max_gap_m)
        es = [p.e_m + x*p.right_e for x in span]
        ns = [p.n_m + x*p.right_n for x in span]
        if not all(map(isfinite, es+ns)):
            raise ValueError("횡단 측선 좌표가 계산 범위를 초과했습니다")
        bounds = shapely.box(min(es)-tol, min(ns)-tol, max(es)+tol, max(ns)+tol)
        segments = self._xyz[self._tree.query(bounds)]
        hits, overlaps = _intersections(segments, p, left, right, self.max_gap_m, tol)
        return hits, overlaps, left, right, self.max_gap_m, p.station_m, tol

    def section(self, position: Position, left_m: float, right_m: float) -> tuple[Point, ...]:
        return _profile(*self._hits(position, left_m, right_m))

    def segments(self, position, left_m, right_m):
        """검토용 유효 구간만 반환한다. 수량 계산의 전폭 조건은 그대로 둔다."""
        hits, overlaps, lo, hi, gap, station, tol = self._hits(position, left_m, right_m)
        _profile(hits, overlaps, lo, hi, gap, station, tol)
        points = []
        for x, z in hits:
            if not points or x-points[-1][0] > tol:
                points.append((x, z))
        for (a, z), (b, h) in pairwise(points):
            if b-a <= gap+tol and max(a, lo) < min(b, hi):
                yield tuple((x, z+(h-z)*(x-a)/(b-a)) for x in (max(a, lo), min(b, hi)))
