"""선형 높이차의 0선과 구간 경계를 잘라 절토와 성토를 각각 적분한다."""
from bisect import bisect_left, bisect_right
from math import fsum, isclose

import numpy as np

from .config import InputError
from .tin_mesh import check


def _clip(poly, axis, limit, keep_less):
    """볼록 다각형을 u, v 또는 높이차 기준의 한쪽 반평면으로 제한한다."""
    if not poly:
        return []
    out = []
    p = poly[-1]
    for q in poly:
        a, b = p[axis]-limit, q[axis]-limit
        if a*b < 0:
            # 경계에 있는 좌표는 정확한 limit으로 둬 연속 절단 시 가짜 폭이 생기지 않게 한다.
            t = a/(a-b)
            out.append(tuple(limit if k == axis else p[k]+t*(q[k]-p[k]) for k in range(3)))
        if b == 0 or (b < 0) == keep_less:
            out.append(q)
        p = q
    return out


def _strip(poly, dimension, lo, hi):
    return _clip(_clip(poly, dimension, lo, False), dimension, hi, True)


def _fan(poly):
    """한 부호인 조각에서 삼각형의 수평 면적과 세 절점 평균 두께를 곱한다."""
    area = volume = 0.
    x, y, z = poly[0]
    for a, b in zip(poly[1:], poly[2:]):
        twice = abs((a[0]-x)*(b[1]-y)-(a[1]-y)*(b[0]-x))
        area += twice
        volume += twice*(z+a[2]+b[2])
    return area/2, abs(volume)/6


def _amount(poly):
    if len(poly) < 3:
        return 0., 0., 0.
    heights = [p[2] for p in poly]
    if min(heights) >= 0:
        area, cut = _fan(poly)
        return area, cut, 0.
    if max(heights) <= 0:
        area, fill = _fan(poly)
        return area, 0., fill
    positive, cut = _fan(_clip(poly, 2, 0., False))
    negative, fill = _fan(_clip(poly, 2, 0., True))
    return positive+negative, cut, fill


def _pieces(poly, edges):
    """누가거리 방향으로 걸친 모든 띠에 해당하는 부분을 각각 돌려준다."""
    xs = [p[0] for p in poly]
    low, high = min(xs), max(xs)
    left = max(0, bisect_right(edges, low)-1)
    right = min(len(edges)-1, bisect_left(edges, high))
    if high <= low:
        return
    for i in range(left, right):
        if edges[i] <= low and edges[i+1] >= high:
            yield i, poly
        else:
            part = _strip(poly, 0, edges[i], edges[i+1])
            if len(part) >= 3:
                yield i, part


def _bands(poly, ranges):
    """횡방향으로 연속된 유효 폭에만 해당하는 면 적분."""
    if not ranges:
        return 0., 0., 0.
    low = min(p[1] for p in poly)
    high = max(p[1] for p in poly)
    index = bisect_right(ranges, low, key=lambda pair: pair[1])
    area = cut = fill = 0.
    for i in range(index, len(ranges)):
        a, b = ranges[i]
        if a >= high:
            break
        if a <= low and b >= high:
            return _amount(poly)
        m, c, f = _amount(_strip(poly, 1, a, b))
        area += m
        cut += c
        fill += f
    return area, cut, fill


def _intercept(poly, position):
    points = []
    p = poly[-1]
    for q in poly:
        a, b = p[0]-position, q[0]-position
        if b == 0:
            points.append((q[1], q[2]))
        elif a*b < 0:
            t = a/(a-b)
            points.append((p[1]+t*(q[1]-p[1]), p[2]+t*(q[2]-p[2])))
        p = q
    if len(points) < 2:
        return None
    y1, z1 = min(points)
    y2, z2 = max(points)
    return (y1, y2, z1, z2) if y2 > y1 else None


def _section(segments, ranges):
    """단면선과 면의 교선에서 0점을 나누고 공유 변은 한 번만 사용한다."""
    width = cut = fill = 0.
    reached = -float("inf")
    pos = 0
    for a, b, za, zb in segments:
        start = max(a, reached)
        if start >= b:
            continue
        reached = b
        while pos < len(ranges) and ranges[pos][1] <= start:
            pos += 1
        for i in range(pos, len(ranges)):
            low, high = ranges[i]
            if low >= b:
                break
            x = max(start, low)
            y = min(b, high)
            length = y-x
            if length <= 0:
                continue
            width += length
            first = za + (x-a)/(b-a)*(zb-za)
            last = za + (y-a)/(b-a)*(zb-za)
            if first*last < 0:
                pos_z, neg_z = max(first, last), -min(first, last)
                cut += length*.5*pos_z**2/(pos_z+neg_z)
                fill += length*.5*neg_z**2/(pos_z+neg_z)
            else:
                area = length*.5*(first+last)
                cut += max(area, 0.)
                fill += max(-area, 0.)
    if width == 0:
        return 0., None, None
    return width, cut, fill


def _assert_equal(a, b, title):
    if not isclose(a, b, rel_tol=1e-8, abs_tol=1e-10):
        raise InputError(f"{title} 검산값이 맞지 않습니다. {a:.10g}, {b:.10g}")


def _grid_values(grid, cols, rows, stations):
    # 단면선이 셀을 지나가면 중심 표고는 유지하고 양쪽 구간에 면적을 나눠 배분한다.
    widths = np.diff(rows)
    parts = np.column_stack((np.isfinite(grid) @ widths,
                             np.fmax(grid, 0) @ widths, np.fmax(-grid, 0) @ widths))
    edges = np.union1d(cols, stations)
    idx = np.searchsorted(cols, edges[:-1], side="right")-1
    pieces = parts[idx]*np.diff(edges)[:, None]
    starts = np.searchsorted(edges, stations[:-1])
    return np.add.reduceat(pieces, starts, axis=0)


def _put(row, method, values, *, matched=False):
    area, cut, fill = [float(v) for v in values]
    if matched:
        area = row[method.removesuffix("_tin")+"_area"]
    else:
        row[method+"_area"] = area
    row[method+"_cut"] = cut if area else None
    row[method+"_fill"] = fill if area else None
    row[method+"_net"] = cut-fill if area else None


def calculate(polygons, origin, stations, sections, grid, cols, rows, bands, cancel):
    """전체 TIN과 각 근사법에 실제로 사용된 영역의 TIN을 각각 계산한다."""
    stations, cols, rows = stations.tolist(), cols.tolist(), rows.tolist()
    n = len(stations)-1
    all_tin = np.zeros((n, 3))
    section_tin = np.zeros((n, 3))
    full_grid = np.all(np.isfinite(grid))
    grid_tin = all_tin if full_grid else np.zeros((n, 3))
    by_grid = _grid_values(grid, cols, rows, stations)
    profiles = [[] for _ in stations]
    clips = points = 0
    for k, poly in enumerate(polygons):
        if k % 512 == 0:
            check(cancel)
        start = bisect_left(stations, min(p[0] for p in poly))
        stop = bisect_right(stations, max(p[0] for p in poly))
        points += stop-start
        if points > 1_000_000 or clips > 4_000_000:
            raise InputError("단면과 격자의 교차 수가 너무 많습니다. 범위를 나누거나 간격을 늘리세요")
        for i in range(start, stop):
            edge = _intercept(poly, stations[i])
            if edge is not None:
                profiles[i].append(edge)
        for i, fragment in _pieces(poly, stations):
            all_tin[i] += _amount(fragment)
            section_tin[i] += _bands(fragment, sections[i])
            if not full_grid:
                for j, piece in _pieces(fragment, cols):
                    clips += 1
                    grid_tin[i] += _bands(piece, bands[j])

    locations = []
    for pos, lines in zip(stations, profiles):
        check(cancel)
        lines.sort()
        width, cut, fill = _section(lines, [(rows[0], rows[-1])])
        locations.append(dict(distance_m=pos-stations[0], coordinate_m=float(origin+pos),
                              width_m=width, cut_m2=cut, fill_m2=fill))
    intervals = []
    for i in range(n):
        check(cancel)
        length = stations[i+1]-stations[i]
        width = fsum(float(b-a) for a, b in sections[i])
        w0, c0, f0 = _section(profiles[i], sections[i])
        w1, c1, f1 = _section(profiles[i+1], sections[i])
        if width and (not w0 or not w1):
            raise InputError("공통 띠의 양 끝에서 단면을 확인할 수 없습니다. 경계와 간격을 확인하세요")
        _assert_equal(width, w0, "시점 공통 폭")
        _assert_equal(width, w1, "종점 공통 폭")
        _assert_equal(width*length, section_tin[i, 0], "구간 단면법 면적")
        _assert_equal(by_grid[i, 0], grid_tin[i, 0], "구간 격자법 면적")
        record = dict(start_m=stations[i]-stations[0], end_m=stations[i+1]-stations[0], length_m=length,
                      valid_width_m=width, start_cut_m2=c0, start_fill_m2=f0, end_cut_m2=c1, end_fill_m2=f1)
        _put(record, "tin", all_tin[i])
        _put(record, "grid", by_grid[i])
        _put(record, "grid_tin", grid_tin[i], matched=True)
        _put(record, "section", (width*length, (c0+c1)*length/2 if width else 0.,
                                 (f0+f1)*length/2 if width else 0.))
        _put(record, "section_tin", section_tin[i], matched=True)
        intervals.append(record)
    return intervals, locations


def totals(intervals):
    stats = {}
    for name in ("tin", "grid", "section", "grid_tin", "section_tin"):
        if not name.endswith("_tin"):
            stats[name+"_area"] = fsum(i[name+"_area"] for i in intervals)
        active = stats[name.removesuffix("_tin")+"_area"] > 0
        for key in ("cut", "fill"):
            label = name+"_"+key
            stats[label] = fsum(i[label] for i in intervals if i[label] is not None) if active else None
        stats[name+"_net"] = stats[name+"_cut"]-stats[name+"_fill"] if active else None
    return stats
