"""진행 축별 격자 적분과 평균단면법. 모든 위치는 겹치는 사각형의 바깥 경계 기준이다."""
from concurrent.futures import CancelledError
from math import ceil, isfinite, ulp

import numpy as np
from rasterio.windows import Window

from .config import InputError


def check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError


def stations(size, step, spacing):
    length = size * step
    count = length / spacing
    if not isfinite(count) or count - 8 * ulp(count) > 50_000:
        raise InputError("구간이 50,000개를 넘습니다. 단면 간격을 늘리세요")
    if size > 2_000_000:
        raise InputError("진행 방향이 2,000,000칸을 넘습니다. 범위를 나누거나 진행 축을 바꾸세요")
    # 0.1 m 셀 세 개 / 0.3 m처럼 반올림 오차 때문에 빈 마지막 구간이 생기지 않게 한다.
    n = max(1, ceil(count - 8 * ulp(count)))
    return np.r_[np.arange(n) * spacing, length]


def _strips(src, axis, n, pieces, cancel):
    """같은 횡방향 위치의 모든 셀을 함께 읽는다. 원본의 첫 행은 북쪽이다."""
    width = src.height if axis == "x" else src.width
    block = max(1, 1_000_000 // pieces)
    for offset in range(0, width, block):
        check(cancel)
        length = min(block, width - offset)
        if axis == "x":
            yield src.read(1, window=Window(0, offset, n, length)).T
        else:
            yield src.read(1, window=Window(offset, 0, length, n))[::-1]


def calculate(src, axis, chainage, cancel):
    """구간 경계에 걸친 셀은 나눠 적분한다. 단면은 셀 중심 높이차로 별도 계산한다."""
    dx, dy = src.res
    if axis == "x":
        n, step, across, origin = src.width, dx, dy, src.bounds.left
    else:
        n, step, across, origin = src.height, dy, dx, src.bounds.bottom

    # 셀 단위 위치. 정수와 반정수에 붙은 연산 오차는 각각 경계와 중심으로 복원한다.
    pos = chainage / step
    snap = np.rint(pos * 2) / 2
    pos = np.where(np.abs(pos - snap) <= 8 * np.spacing(pos), snap, pos)
    edges = np.union1d(np.arange(n + 1), pos)
    cell = edges[:-1].astype(np.intp)
    weight = np.diff(edges) * step * across
    starts = np.searchsorted(edges, pos[:-1])

    # 양 끝 반 셀은 가장 가까운 중심값을 유지한다. 정확한 중심은 한 칸으로 충분하다.
    center = np.clip(pos - 0.5, 0, n - 1)
    left, right = np.floor(center).astype(np.intp), np.ceil(center).astype(np.intp)
    fraction = (center - left)[:, None]
    sections = dict(station_m=chainage, coordinate_m=origin + chainage)
    intervals = dict(start_m=chainage[:-1], end_m=chainage[1:], length_m=np.diff(chainage))
    intervals["area_m2"] = intervals["length_m"] * across * (src.height if axis == "x" else src.width)
    for name in ("valid_width_m", "cut_m2", "fill_m2"):
        sections[name] = np.zeros_like(pos)
    for name in ("valid_m2", "cut_m3", "fill_m3", "comparable_m2", "comparable_cut_m3",
                 "comparable_fill_m3", "start_cut_m2", "end_cut_m2", "start_fill_m2", "end_fill_m2"):
        intervals[name] = np.zeros_like(starts, dtype=float)

    for strip in _strips(src, axis, n, len(cell), cancel):
        sample = strip[left] * (1 - fraction) + strip[right] * fraction
        valid = np.isfinite(sample)
        sections["valid_width_m"] += valid.sum(axis=1) * across
        # 양 끝에서 같은 폭이어도 그 사이에 결측이 있으면 해당 띠의 토량을 추정하지 않는다.
        present = np.isfinite(strip[cell])
        joint = valid[:-1] & valid[1:] & np.logical_and.reduceat(present, starts, axis=0)
        intervals["comparable_m2"] += joint.sum(axis=1) * across * intervals["length_m"]
        intervals["valid_m2"] += np.add.reduceat(present.sum(axis=1) * weight, starts)
        for name, sign in (("cut", 1), ("fill", -1)):
            # 격자법은 셀의 부호를 그대로 사용한다.
            volume = np.maximum(sign * strip[cell], 0) * weight[:, None]
            intervals[f"{name}_m3"] += np.add.reduceat(volume.sum(axis=1, where=present), starts)
            bands = np.add.reduceat(volume, starts, axis=0)
            intervals[f"comparable_{name}_m3"] += bands.sum(axis=1, where=joint)
            # 평균단면법은 높이차를 먼저 보간한 뒤 절토와 성토를 분리한다.
            area = np.maximum(sign * sample, 0) * across
            sections[f"{name}_m2"] += area.sum(axis=1, where=valid)
            intervals[f"start_{name}_m2"] += area[:-1].sum(axis=1, where=joint)
            intervals[f"end_{name}_m2"] += area[1:].sum(axis=1, where=joint)

    for name in ("cut", "fill"):
        sections[f"{name}_m2"][sections["valid_width_m"] == 0] = np.nan
        avg = (intervals[f"start_{name}_m2"] + intervals[f"end_{name}_m2"]) * 0.5
        intervals[f"section_{name}_m3"] = avg * intervals["length_m"]
        intervals[f"delta_{name}_m3"] = intervals[f"section_{name}_m3"] - intervals[f"comparable_{name}_m3"]
    for prefix in ("", "comparable_", "section_", "delta_"):
        intervals[prefix + "net_m3"] = intervals[prefix + "cut_m3"] - intervals[prefix + "fill_m3"]
    # 면적이 없는 구간은 부피가 0인 구간과 구별한다. CSV와 Excel에서는 빈칸이다.
    for name, values in intervals.items():
        if name in ("cut_m3", "fill_m3", "net_m3"):
            values[intervals["valid_m2"] == 0] = np.nan
        elif name.endswith(("_m2", "_m3")) and name not in ("area_m2", "valid_m2", "comparable_m2"):
            values[intervals["comparable_m2"] == 0] = np.nan
    return sections, intervals
