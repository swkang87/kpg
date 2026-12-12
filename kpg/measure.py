"""점군에서 선택한 동·북·높이 좌표의 거리, 평면 면적, 수평 기준면 대비 체적."""
from concurrent.futures import CancelledError
from dataclasses import dataclass
from math import atan2, ceil, degrees, hypot, isfinite, ulp
from numbers import Real

import numpy as np
import shapely

from .config import InputError, boolean
from .measure_source import batches, check_index


# 칸마다 면적·높이차 합·점 수를 8바이트씩 저장한다. 원본 점 수와 무관하게 약 96 MB 이내.
MAX_CELLS = 4_000_000
BLOCK = 16_384


@dataclass(frozen=True)
class Distance:
    horizontal: float
    slope_length: float
    dz: float
    grade: float | None
    azimuth: float | None


@dataclass(frozen=True)
class Area:
    area: float
    perimeter: float


@dataclass(frozen=True)
class Volume:
    area: float
    perimeter: float
    base_z: float
    step: float
    cut: float
    fill: float
    covered_area: float
    points: int

    @property
    def net(self):
        return self.cut - self.fill

    @property
    def coverage(self):
        return self.covered_area / self.area


def _vertices(vertices):
    try:
        values = np.asarray(vertices, dtype=object)
        if (values.ndim == 2 and values.shape[1] == 3
                and all(isinstance(v, Real) and not isinstance(v, bool) for v in values.flat)):
            xyz = values.astype(np.float64)
            if np.isfinite(xyz).all():
                return xyz
    except (TypeError, ValueError, OverflowError):
        pass
    raise InputError("측정점마다 유한한 동·북·높이 좌표를 지정하세요")


def distance(vertices) -> Distance:
    xyz = _vertices(vertices)
    if len(xyz) != 2:
        raise InputError("거리 측정에는 두 점이 필요합니다")
    east, north, dz = (float(b) - float(a) for a, b in zip(*xyz))
    horizontal = hypot(east, north)
    length = hypot(horizontal, dz)
    if not length:
        raise InputError("같은 점을 두 번 선택했습니다")
    grade = dz / horizontal * 100 if horizontal else None
    azimuth = degrees(atan2(east, north)) % 360 if horizontal else None
    if not isfinite(length) or (grade is not None and not isfinite(grade)):
        raise InputError("거리 또는 경사가 수치 범위를 벗어났습니다")
    return Distance(horizontal, length, dz, grade, azimuth)


def _polygon(vertices):
    xy = _vertices(vertices)[:, :2]
    if len(xy) > 1 and np.array_equal(xy[0], xy[-1]):
        xy = xy[:-1]
    if len(xy) < 3 or len(np.unique(xy, axis=0)) != len(xy):
        raise InputError("서로 다른 평면 위치에 측정점을 3개 이상 선택하세요")
    # 큰 투영 좌표를 원점으로 옮긴 뒤 평면 연산을 한다.
    low = xy.min(axis=0)
    with np.errstate(over="ignore", invalid="ignore"):
        local = xy - low
        if not np.isfinite(local).all():
            raise InputError("다각형의 좌표 범위가 너무 큽니다")
        polygon = shapely.Polygon(local)
        if not polygon.is_valid or not 0 < polygon.area < float("inf") or not isfinite(polygon.length):
            raise InputError("다각형이 스스로 교차하거나 면적을 구할 수 없습니다")
    return polygon, low, xy.max(axis=0)


def area(vertices) -> Area:
    polygon, _, _ = _polygon(vertices)
    return Area(polygon.area, polygon.length)


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError


def _shape(span, step, tol):
    # 0.3 / 0.1처럼 경계가 정수 배에서 부동소수점 오차만큼 벗어나도 빈 칸을 추가하지 않는다.
    sizes = []
    for extent in span:
        ratio = float(extent) / step
        if not isfinite(ratio) or ratio > MAX_CELLS + 1:
            raise InputError("격자 간격을 늘리거나 측정 범위를 줄이세요")
        n = round(ratio)
        sizes.append(n if n and abs(extent - n * step) <= tol else max(1, ceil(ratio)))
    if sizes[0] * sizes[1] > MAX_CELLS:
        raise InputError(f"외접 사각형이 {MAX_CELLS:,}칸을 넘습니다. 격자 간격을 늘리거나 측정 범위를 줄이세요")
    return sizes


def _grid(polygon, span, shape, step, margin, cancel):
    """칸별 교차 면적과 점 선택 경계. 축에 평행한 직사각형은 원본 조회만으로 선택이 끝난다."""
    nx, ny = shape
    if polygon.equals(shapely.box(0, 0, *span)):
        widths = np.full(nx, step)
        heights = np.full(ny, step)
        widths[-1], heights[-1] = span - np.array([nx - 1, ny - 1]) * step
        return np.outer(heights, widths).ravel(), None

    shapely.prepare(polygon)
    weights = np.zeros(nx * ny)
    for start in range(0, len(weights), BLOCK):
        _check(cancel)
        block = weights[start:start + BLOCK]
        row, col = np.divmod(np.arange(start, start + len(block)), nx)
        boxes = shapely.box(col * step, row * step,
                            np.where(col == nx - 1, span[0], (col + 1) * step),
                            np.where(row == ny - 1, span[1], (row + 1) * step))
        full = shapely.covers(polygon, boxes)
        block[full] = shapely.area(boxes[full])
        partial = ~full & shapely.intersects(polygon, boxes)
        block[partial] = shapely.area(shapely.intersection(polygon, boxes[partial]))
    # 투영 좌표끼리 빼면 사선 위의 점도 반올림 오차로 다각형 바깥에 놓일 수 있다.
    # 점 선택에만 여유를 둔다. 위에서 계산한 교차 면적은 원래 다각형 그대로다.
    selection = polygon.buffer(margin)
    shapely.prepare(selection)
    return weights, selection


def _cells(xy, weights, shape, step, tol):
    # 격자선은 동·북 칸에 한 번만 넣고, 맨 바깥 경계는 마지막 칸에 포함한다.
    nx, ny = shape
    limit = np.array([nx - 1, ny - 1])
    col, row = np.minimum(((xy + tol) / step).astype(np.int64), limit).T
    ids = row * nx + col
    # 오목한 모서리에서 동·북 칸이 밖이거나 반올림 오차 폭만큼만 걸치면 안쪽 칸을 찾는다.
    sliver = tol * step
    edge = np.flatnonzero(weights[ids] <= sliver)
    if len(edge):
        west, south = np.minimum(((xy[edge] - tol) / step).astype(np.int64), limit).T
        for other in (row[edge] * nx + west, south * nx + col[edge], south * nx + west):
            current = weights[ids[edge]]
            use = (current <= sliver) & (weights[other] > current)
            ids[edge[use]] = other[use]
        if (weights[ids[edge]] == 0).any():
            raise InputError("다각형 경계의 점을 격자에 배정하지 못했습니다")
    return ids


def volume(index, vertices, *, base_z, step=0.5, ground=False, cancel=None) -> Volume:
    """남서쪽 외접점에서 시작한 격자의 평균 높이를 쓴다. 빈 칸은 합계와 유효 면적에서 뺀다."""
    check_index(index, cancel)
    boolean(ground, "지면 분류")
    try:
        if any(isinstance(v, bool) or not isinstance(v, Real) or not isfinite(v) for v in (base_z, step)):
            raise InputError("유한한 기준 높이와 격자 간격을 지정하세요")
        base_z, step = float(base_z), float(step)
    except OverflowError as exc:
        raise InputError("기준 높이와 격자 간격의 수치 범위를 확인하세요") from exc
    polygon, low, high = _polygon(vertices)
    tol = 4 * ulp(float(np.abs([low, high]).max()))
    if step <= 2 * tol:
        raise InputError("격자 간격은 양수이고 좌표의 수치 정밀도보다 커야 합니다")
    span = high - low
    shape = _shape(span, step, tol)
    margin = tol / 2
    weights, selection = _grid(polygon, span, shape, step, margin, cancel)
    sums = np.zeros(len(weights))
    counts = np.zeros(len(weights), dtype=np.int64)
    for xyz in batches(index, low - margin, high + margin, ground=ground, cancel=cancel):
        xy = np.clip(xyz[:, :2] - low, 0, span)
        z = xyz[:, 2]
        if selection is not None:
            inside = shapely.intersects_xy(selection, xy[:, 0], xy[:, 1])
            xy, z = xy[inside], z[inside]
        ids = _cells(xy, weights, shape, step, tol)
        np.add.at(counts, ids, 1)
        with np.errstate(over="ignore", invalid="ignore"):
            np.add.at(sums, ids, z - base_z)

    points = int(counts.sum())
    if not points:
        raise InputError("다각형 안에 사용할 점이 없습니다. 측정 범위와 지면 분류를 확인하세요")
    # 높이차를 칸별로 먼저 평균한다. 점이 촘촘한 칸이 과대 반영되지 않는다.
    weights[counts == 0] = 0
    np.divide(sums, counts, out=sums, where=counts > 0)
    with np.errstate(over="ignore", invalid="ignore"):
        sums *= weights
        cut = float(sums.sum(where=sums > 0))
        fill = abs(float(sums.sum(where=sums < 0)))
    covered = min(float(weights.sum()), polygon.area)
    if not np.isfinite(sums).all() or not isfinite(cut + fill) or not covered > 0:
        raise InputError("체적 또는 유효 면적을 계산할 수 없습니다")
    check_index(index, cancel)
    return Volume(polygon.area, polygon.length, base_z, step, cut, fill, covered, points)
