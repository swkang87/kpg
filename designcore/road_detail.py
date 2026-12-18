"""측점별 차로·노견과 L형 측구 1을 포함하는 도로 횡단. 거리와 표고는 m."""
from bisect import bisect_left
from dataclasses import dataclass, replace
from math import hypot

from .geometry import number
from .ground_features import clip
from .model import Point
from .road_edges import Edges, Side


@dataclass(frozen=True)
class Detail:
    median: float
    shoulder: float
    rounding: float
    rates: tuple

    def at(self, station):
        i = bisect_left(self.rates, station, key=lambda row: row[0])
        if i < len(self.rates) and self.rates[i][0] == station:
            return self.rates[i][1:]
        if not i or i == len(self.rates):
            raise ValueError(f"{station:g} m 측점이 편경사 입력 범위를 벗어납니다.")
        a, b = self.rates[i-1:i+1]
        t = (station-a[0])/(b[0]-a[0])
        return tuple(x+(y-x)*t for x, y in zip(a[1:], b[1:]))


def read_detail(raw):
    keys = ("median_half_m", "shoulder_m", "rounding_m", "rates")
    if not isinstance(raw, dict) or raw.keys() != set(keys):
        raise ValueError("중앙분리대 반폭, 노견 폭, 라운딩 길이와 편경사 표를 확인하세요.")
    m, w, r = (float(number(raw[k], "횡단 길이")) for k in keys[:3])
    if not (0 < m and 0 < w and 0 <= r):
        raise ValueError("중앙분리대 반폭과 노견 폭은 양수, 라운딩은 0 이상이어야 합니다.")
    rates = raw["rates"]
    if not isinstance(rates, list) or not 2 <= len(rates) <= 100000:
        raise ValueError("시점부터 종점까지 편경사를 두 행 이상 입력하세요.")
    table = []
    for row in rates:
        if not isinstance(row, list) or len(row) != 5:
            raise ValueError("측점과 좌우 차로·노견 편경사 네 값을 확인하세요.")
        values = tuple(float(number(v, "측점 및 편경사")) for v in row)
        if values[0] < 0 or table and table[-1][0] >= values[0]:
            raise ValueError("편경사 측점은 중복 없이 오름차순으로 입력하세요.")
        if any(abs(v) >= 100 for v in values[1:]):
            raise ValueError("차로와 노견 편경사는 절댓값 100% 미만으로 입력하세요.")
        table.append(values)
    return Detail(m, w, r, tuple(table))


def _gutter(width, height, sign, depth, grade):
    # L형 1. 바닥 폭 0.50, 낙차 0.05, 벽체 높이 0.50, 배면 여유 0.30.
    # 포장 저면의 노견 연장선과 측구 뒤 굴착선(0.3:1)의 교점.
    foot = (1.09 + .3*(.25-depth))/(1-.3*grade)
    if not 0 < foot < 1.09:
        raise ValueError("포장 저면과 L형 측구 굴착선이 만나지 않습니다. 포장 두께와 노견 경사를 확인하세요.")
    # 배면 4%와 굴착선의 교점
    join = (1.09+.3*(.50-.79*.04))/(1-.3*.04)
    shape = [(0, 0), (.50, -.05), (.59, .25), (.79, .25), (.79, -.25),
             (.50, -.25), (0, -.25), (0, 0)]
    lines = list(zip(shape, shape[1:]))
    lines.extend([((.79, .25), (1.79, .29)), ((.79, -.25), (1.09, -.25)),
                  ((1.09, -.25), (join, .25+.04*(join-.79)))])
    structure = [[[sign*(width+x), height+z] for x, z in pair] for pair in lines]
    bottom = [(foot, grade*foot), (1.09, depth-.25),
              (join, depth+.25+.04*(join-.79)), (1.79, depth+.29)]
    return structure, tuple(bottom)


def section(detail, station, template, edges, fh, edits):
    rates = list(detail.at(station))
    top, bottom, parts, sides = [], [], [], []
    depth = template.pavement_m
    for i, (name, sign) in enumerate((("left", -1), ("right", 1))):
        side, edge = getattr(template, name), getattr(edges, name)
        if edge.path or side.extension_m or not edge.slope:
            raise ValueError("L형 측구는 좌우 사면을 켜고 기존 구조물 경로와 저면 연장 폭을 해제한 뒤 적용하세요.")
        if name+"_slope_pct" in edits:
            rates[i] = side.slope_pct
        w, m = side.width_m, detail.median
        lane = w-detail.shoulder
        if lane <= m+.25:
            raise ValueError("반폭에서 중앙분리대, 측대 0.25 m와 노견을 빼고 차로 폭이 남아야 합니다.")
        z = fh + (lane-m)*rates[i]/100
        grade = rates[i+2]/100
        end = z + detail.shoulder*grade
        top.append([Point(sign*m, fh), Point(sign*lane, z), Point(sign*w, end)])
        bottom.append([Point(p.offset_m, p.elevation_m-depth) for p in top[-1]])
        lines, path = _gutter(w, end, sign, depth, grade)
        parts.extend(lines)
        sides.append(Side(path, edge.slope))

    def join(points, z):
        return (*reversed(points[0]), Point(0., z), *points[1])

    info = dict(rates=rates, gutters=parts, median_edge_m=detail.median+.25,
                slope_starts=[-(template.left.width_m+sides[0].path[-1][0]),
                              template.right.width_m+sides[1].path[-1][0]])
    return join(top, fh), join(bottom, fh-depth), Edges(*sides), info


def finish(detail, edges, ground, design, info):
    """기존 사면 탐색으로 구한 첫 교점을 기준으로 지반과 접하는 포물선을 만든다."""
    result = list(design)
    slopes = []
    for i, sign, edge in ((0, -1, edges.left), (-1, 1, edges.right)):
        tip, hit = design[i-sign], design[i]
        run = sign*(hit.offset_m-tip.offset_m)
        cut = hit.elevation_m > tip.elevation_m
        hv = edge.slope.cut_hv if cut else edge.slope.fill_hv
        if (abs(tip.offset_m-info["slope_starts"][i]) > 1e-7
                or run <= 0 or abs(run-abs(hit.elevation_m-tip.elevation_m)*hv) > 1e-7):
            raise ValueError("측구 배면과 사면의 지반 교점을 확인하세요.")
        points = [tip, hit]
        r = detail.rounding
        if r:
            # 사면을 따라 r만큼 안쪽에서 시작한다. 짧은 사면은 시점까지만 쓴다.
            half = min(run, r*hv/hypot(hv, 1.))
            x, z = hit.offset_m, hit.elevation_m
            start = tip.offset_m if half == run else x-sign*half
            end = x+sign*r
            if sign*(ground[i].offset_m-end) < 0:
                raise ValueError("사면 라운딩 끝까지 지반이 없습니다. 조사 폭과 사면 탐색 폭을 확인하세요.")
            span = clip(ground, min(start, end), max(start, end))
            if not span or any(abs(p.elevation_m-z) > 1e-8 for p in span):
                raise ValueError("경사 지반의 라운딩은 미지원입니다. 길이를 0으로 지정하거나 지반을 확인하세요.")
            dz = -half/hv if cut else half/hv
            arc = [Point(x+sign*half*(j/3-1), z+dz*(1-j/6)**2) for j in range(1, 7)]
            points = [tip] + ([Point(start, z+dz)] if half < run else []) + arc + [Point(end, z)]
            if sign < 0:
                result[:1] = reversed(points[1:])
            else:
                result[-1:] = points[1:]
        slopes.append(dict(cut=cut, points=[[p.offset_m, p.elevation_m] for p in points]))
    info["slopes"] = slopes
    clipped = clip(ground, result[0].offset_m, result[-1].offset_m)
    return tuple(replace(p, point_seq=j) for j, p in enumerate(clipped, 1)), tuple(result)
