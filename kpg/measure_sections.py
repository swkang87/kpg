"""선택한 두 점의 평면 직선을 기준으로 원본 점군에서 종단과 횡단을 추출한다."""
from concurrent.futures import CancelledError
from dataclasses import dataclass
from math import ceil, hypot, isfinite
from numbers import Real

import numpy as np

from .config import InputError
from .measure_source import batches, check_index


MAX_SECTIONS = 10_000
MAX_BINS = 500_000
MAX_POINTS = 5_000_000  # 띠가 겹치면 단면별로 한 번씩 센다.


@dataclass
class Profile:
    station: float | None  # 종단은 None, 횡단은 시작점에서 잰 평면거리(m)
    offsets: np.ndarray    # 종단은 누적거리, 횡단은 진행 방향의 왼쪽(-)·오른쪽(+) 거리
    heights: np.ndarray    # 점이 없는 칸은 NaN으로 선을 끊는다.
    counts: np.ndarray


def _distance(value, label, maximum):
    if isinstance(value, bool) or not isinstance(value, Real) or not 0.01 <= value <= maximum:
        raise InputError(f"{label}은 0.01~{maximum} m 범위의 수로 지정하세요")
    return float(value)


def _line(vertices):
    try:
        points = np.asarray(vertices, dtype=object)
        if points.shape != (2, 3) or any(not isinstance(v, Real) or isinstance(v, bool) for v in points.flat):
            raise ValueError
        points = points.astype(np.float64)
        if not np.isfinite(points).all():
            raise ValueError
    except (TypeError, ValueError, OverflowError) as exc:
        raise InputError("종횡단에는 동쪽, 북쪽, 높이 좌표가 있는 시작점과 끝점이 필요합니다") from exc
    a, b = points[:, :2]
    with np.errstate(over="ignore"):
        delta = b - a
    length = hypot(*delta)
    # 큰 투영 좌표를 빼고 회전할 때 측점과 칸 경계에 생기는 반올림 오차만 허용한다.
    tol = 8 * np.finfo(float).eps * max(1., length, np.abs(points[:, :2]).max())
    if not isfinite(length) or length <= tol:
        raise InputError("종횡단의 시작점과 끝점은 평면 위치가 달라야 합니다")
    if tol >= 0.005:
        raise InputError("좌표가 너무 커서 종횡단의 최소 거리 칸을 구별할 수 없습니다")
    return a, b, delta / length, length, tol


def _centers(start, stop, size, step):
    left = start + np.arange(size) * step
    return (left + np.minimum(left + step, stop)) / 2


def _crossings(along, across, stations, width, half, tol, remaining):
    """각 점이 속한 모든 횡단을 구한다. 마지막 측점의 간격은 spacing보다 짧을 수 있다."""
    rows = np.flatnonzero(np.abs(across) <= width + tol)
    first = np.searchsorted(stations, along[rows] - half - tol)
    stop = np.searchsorted(stations, along[rows] + half + tol, side="right")
    repeats = stop - first
    count = int(repeats.sum())
    if count > remaining:
        raise InputError(f"종횡단에 포함된 점이 {MAX_POINTS:,}개를 넘습니다. 띠 폭이나 추출 범위를 줄이세요")
    # 가변 길이의 [first, stop) 구간을 한 배열로 펼친다. 점 수 x 횡단 수 행렬은 만들지 않는다.
    starts = repeats.cumsum() - repeats
    section = np.repeat((first - starts).astype(np.int32), repeats)
    section += np.arange(count, dtype=np.int32)
    return np.repeat(rows, repeats), section


def _summarize(parts, offsets, sums):
    """페이지별 중앙값을 평균하지 않고 같은 칸의 원본 높이를 모두 합쳐 중앙값을 구한다."""
    if not parts:
        raise InputError("종횡단 띠 안에 점이 없습니다. 위치와 띠 폭, 지면 분류 조건을 확인하세요")
    labels = np.concatenate([part[0] for part in parts])
    z = np.concatenate([part[1] for part in parts])
    parts.clear()
    counts = np.bincount(labels, minlength=len(offsets))
    filled = counts > 0
    np.divide(sums, counts, out=offsets, where=filled)
    order = np.lexsort((z, labels))
    sizes = counts[filled]
    starts = sizes.cumsum() - sizes
    lower = z[order[starts + (sizes - 1) // 2]]
    upper = z[order[starts + sizes // 2]]
    heights = np.full(len(offsets), np.nan)
    heights[filled] = lower * 0.5 + upper * 0.5
    return heights, counts


def profiles(index, vertices, *, step=0.5, band=0.5, spacing=5.0, width=5.0, ground=False,
             cancel=None) -> list[Profile]:
    """첫 항목은 종단, 이후는 시점과 종점을 포함한 횡단이다. band는 띠 전체 폭, width는 편측 폭이다.

    거리 칸은 종단 0 m, 횡단 왼쪽 끝에서 시작한다. 경계점은 다음 칸, 마지막 끝점은 마지막 칸에 둔다.
    채운 칸은 실제 거리 평균과 높이 중앙값, 빈 칸은 칸 중심 거리와 NaN을 반환한다.
    """
    if cancel is not None and cancel.is_set():
        raise CancelledError
    step = _distance(step, "거리 칸 간격", 1000)
    half = _distance(band, "띠 폭", 1000) / 2
    spacing = _distance(spacing, "횡단 간격", 10000)
    width = _distance(width, "편측 폭", 10000)
    start, end, tangent, length, tol = _line(vertices)
    right = np.array([tangent[1], -tangent[0]])
    intervals = ceil((length - tol) / spacing)
    if intervals + 1 > MAX_SECTIONS:
        raise InputError(f"횡단은 양 끝을 포함해 {MAX_SECTIONS:,}개까지 가능합니다. 횡단 간격을 늘리세요")
    n = ceil((length - tol) / step)
    m = ceil((2 * width - tol) / step)
    total = n + m * (intervals + 1)
    if total > MAX_BINS:
        raise InputError(f"종횡단 거리 칸이 {MAX_BINS:,}개를 넘습니다. 거리 칸이나 횡단 간격을 늘리세요")
    stations = np.r_[np.arange(intervals) * spacing, length]
    sums = np.zeros(total)
    parts = []
    remaining = MAX_POINTS

    def record(values, heights, base, begin, bins):
        if len(values):
            labels = ((values - begin + tol) / step).astype(np.int32)
            np.minimum(labels, bins - 1, out=labels)
            labels += base
            np.add.at(sums, labels, values)
            parts.append((labels, heights))

    # 띠 전체를 포함하는 사각형으로 색인을 한 번 조회하고 종단과 모든 횡단에서 함께 쓴다.
    margin = np.abs(tangent) * half + np.abs(right) * max(width, half) + tol
    low, high = np.minimum(start, end) - margin, np.maximum(start, end) + margin
    for xyz in batches(index, low, high, ground=ground, cancel=cancel):
        if cancel is not None and cancel.is_set():
            raise CancelledError
        if not np.isfinite(xyz).all():
            raise InputError("종횡단에 사용할 점군 좌표가 유한하지 않습니다")
        delta = xyz[:, :2] - start
        along = delta @ tangent
        across = delta @ right
        on_line = (along >= -tol) & (along <= length + tol) & (np.abs(across) <= half + tol)
        remaining -= int(on_line.sum())
        rows, sections = _crossings(along, across, stations, width, half, tol, remaining)
        remaining -= len(rows)
        record(np.clip(along[on_line], 0, length), xyz[on_line, 2], 0, 0, n)
        record(np.clip(across[rows], -width, width), xyz[rows, 2], n + sections * m, -width, m)

    offsets = np.r_[_centers(0, length, n, step),
                    np.tile(_centers(-width, width, m, step), len(stations))]
    heights, counts = _summarize(parts, offsets, sums)
    result = [Profile(None, offsets[:n], heights[:n], counts[:n])]
    for i, station in enumerate(stations):
        span = slice(n + i * m, n + (i + 1) * m)
        result.append(Profile(float(station), offsets[span], heights[span], counts[span]))
    check_index(index, cancel)
    return result
