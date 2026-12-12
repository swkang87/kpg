"""직선 기선의 평행 횡단으로 볼록 단지 블록별 절토·성토를 계산한다."""
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise
from math import fsum, hypot, isfinite, ulp

from shapely import Polygon, STRtree
from shapely.errors import GEOSException

from .geometry import number, profile
from .model import Point, Section
from .quantity import _volume
from .road import _out
from .road_edges import _clip, _coords, _first_hit, build_edges


def _pair(value, name):
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        raise ValueError(f"{name}에 좌표 두 개가 필요합니다")
    return tuple(number(v, name) for v in value)


@dataclass(frozen=True)
class _Line:
    station_m: float
    e_m: float
    n_m: float
    right_e: float
    right_n: float
    ground: list


def _sections(raw):
    if not isinstance(raw, (list, tuple)) or len(raw) < 2:
        raise ValueError("직선 기선의 평행 측선이 두 개 이상 필요합니다")
    lines = []
    fields = ("station_m", "e_m", "n_m", "right_e", "right_n")
    for i, row in enumerate(raw, 1):
        if not isinstance(row, dict) or not {*fields, "ground"} <= row.keys():
            raise ValueError(f"{i}번째 측선의 측점, 좌표, 우측 방향과 지반선을 확인하세요")
        s, e, n, u, v = (_out(number(row[k], f"측선 {i} {k}")) for k in fields)
        if s < 0 or lines and s <= lines[-1].station_m:
            raise ValueError(f"{i}번째 측점은 0 이상이며 오름차순이어야 합니다")
        if abs(hypot(u, v)-1) > 1.e-12:
            raise ValueError(f"{i}번째 측선의 우측 방향은 단위벡터여야 합니다")
        if lines:
            origin = lines[0]
            ds = s - origin.station_m
            tol = max(1.e-8, 8*ulp(max(abs(e), abs(n), ds)))
            if (hypot(u-origin.right_e, v-origin.right_n) > 1.e-12 or
                    hypot(e-origin.e_m + ds*v, n-origin.n_m - ds*u) > tol):
                raise ValueError(f"{i}번째 측선이 같은 직선 기선의 측점 및 방향과 맞지 않습니다")
        if not isinstance(row["ground"], (list, tuple)):
            raise ValueError(f"{i}번째 측선 지반에는 정점 목록이 필요합니다")
        data = []
        for p in row["ground"]:
            if not isinstance(p, Point):
                x, z = _pair(p, "지반 정점")
                p = Point(_out(x), _out(z))
            data.append(p)
        lines.append(_Line(s, e, n, u, v, _coords(data, f"측선 {i} 지반")))
    return lines


def _blocks(raw):
    if not isinstance(raw, (list, tuple)) or not raw:
        raise ValueError("단지 블록 목록이 필요합니다")
    ids, polygons = set(), []
    keys = {"id", "boundary", "elevation_m"}
    for b in raw:
        if not isinstance(b, dict) or not keys <= b.keys() <= keys | {"grade_e_pct", "grade_n_pct", "slope"}:
            raise ValueError("블록 id, boundary, elevation_m과 선택 경사·사면 항목을 확인하세요")
        name = b["id"]
        if (not isinstance(name, str) or not name or name.strip() != name or not name.isprintable()
                or name[0] in "=+-@" or len(name) > 128 or name in ids):
            raise ValueError("블록 이름은 중복과 수식 기호가 없는 1~128자여야 합니다")
        ids.add(name)
        if not isinstance(b["boundary"], (list, tuple)):
            raise ValueError(f"블록 {name} 경계에는 [동, 북] 좌표 목록이 필요합니다")
        vertices = [_pair(p, f"블록 {name} 경계") for p in b["boundary"]]
        if vertices and vertices[0] == vertices[-1]:
            vertices.pop()
        if len(vertices) < 3 or len(set(vertices)) != len(vertices):
            raise ValueError(f"블록 {name} 경계에 중복 없는 꼭짓점이 세 개 이상 필요합니다")
        poly = Polygon(vertices)
        if not poly.is_valid or not isfinite(poly.area) or poly.area <= 0:
            raise ValueError(f"블록 {name}의 자기 교차와 경계 면적을 확인하세요")
        if not poly.equals(poly.convex_hull):
            raise ValueError(f"블록 {name}의 오목 경계는 볼록 다각형으로 나누세요")
        polygons.append(poly)
    index = STRtree(polygons)
    for i, poly in enumerate(polygons):
        for j in index.query(poly):
            if j < i and poly.relate_pattern(polygons[j], "T********"):
                raise ValueError(f"블록 {raw[j]['id']}와 {raw[i]['id']}의 내부가 겹칩니다")
    return polygons


def _corners(b, poly, origin, stations):
    """첫 평면 꼭짓점에서 동·북 구배를 적용한다. 꼭짓점을 건너뛴 구간은 만들지 않는다."""
    z = number(b["elevation_m"], "계획 표고")
    ge = number(b.get("grade_e_pct", 0), "동쪽 구배") / 100
    gn = number(b.get("grade_n_pct", 0), "북쪽 구배") / 100
    e0, n0 = _pair(poly.exterior.coords[0], "기준점")
    eo, no = _pair((origin.e_m, origin.n_m), "기선 시점")
    u, v = _pair((origin.right_e, origin.right_n), "우측 방향")
    result = []
    for raw in poly.exterior.coords:
        e, n = _pair(raw, "경계점")
        station = _out(stations[0] - (e-eo)*v + (n-no)*u)
        i = bisect_left(stations, station)
        nearest = min(range(max(i-1, 0), min(i+1, len(stations))),
                      key=lambda k: abs(float(stations[k])-station))
        tol = max(1.e-8, 8*ulp(max(abs(origin.e_m), abs(origin.n_m), abs(station))))
        if abs(float(stations[nearest])-station) > tol:
            raise ValueError(f"블록 {b['id']} 경계 꼭짓점 투영 측점 {station:g} m가 누락됐습니다")
        offset = (e-eo)*u + (n-no)*v
        height = z + (e-e0)*ge + (n-n0)*gn
        result.append((nearest, offset, height))
    return result


def _ranges(corners, stations):
    # 측선과 평행한 경계는 양 꼭짓점을 그대로 사용한다. 나머지 변은 내부 측점에서만 보간한다.
    hits = defaultdict(list)
    for a, b in pairwise(corners):
        hits[a[0]].append(a[1:])
        (i, x, z), (j, y, w) = sorted((a, b))
        for k in range(i+1, j):
            t = (stations[k]-stations[i]) / (stations[j]-stations[i])
            hits[k].append((x+(y-x)*t, z+(w-z)*t))
    if len(hits) < 2:
        raise ValueError("단지 시점과 종점의 측점 거리를 구분할 수 없습니다")
    for i in sorted(hits):
        yield i, min(hits[i]), max(hits[i])


def _slice(ground, left, right, slope):
    base = [left] if left == right else [left, right]
    if not ground or ground[0][0] > left[0] or ground[-1][0] < right[0]:
        return [], base, "블록 폭을 덮는 지반이 없습니다"
    design = base.copy()
    if slope:
        for sign, tip in ((-1, left), (1, right)):
            hit = _first_hit(ground, tip, sign, slope)
            if hit is None:
                side = "좌측" if sign < 0 else "우측"
                return [], base, f"{side} 사면이 관측 지반과 최대 폭 안에서 만나지 않습니다"
            if hit != tip:
                design.insert(0 if sign < 0 else len(design), hit)
    clipped = _clip(ground, design[0][0], design[-1][0])
    if slope and len(design) > 1:
        for i, neighbor in ((0, 1), (-1, -2)):
            clipped[i] = design[i]
            if clipped[i] == clipped[neighbor]:
                clipped.pop(i)
    return clipped, design, ""


def _row(b, line, left, right, slope, face):
    def point(pair):
        return tuple(number(_out(v), "블록 교점") for v in pair)

    left, right = point(left), point(right)
    data, plan, issue = _slice(line.ground, left, right, slope)
    ground, design = ([[_out(x), _out(z)] for x, z in p] for p in (data, plan))
    cut = fill = None
    if not issue:
        if len(design) == 1:
            cut = fill = 0.
        else:
            section = Section(b["id"], str(line.station_m), line.station_m, face, b["id"],
                              tuple(Point(*p) for p in ground), tuple(Point(*p) for p in design))
            current, issue = profile(section)
            if current:
                cut, fill = current.cut, current.fill
    return dict(block_id=b["id"], station_m=line.station_m, e_m=line.e_m, n_m=line.n_m,
                right_e=line.right_e, right_n=line.right_n, face=face,
                left_m=_out(left[0]), right_m=_out(right[0]), ground=ground, design=design,
                cut_m2=cut, fill_m2=fill, issue=issue)


def _accumulate(row, prior, length):
    row["length_m"] = length
    for kind in ("cut", "fill"):
        area, volume, total = kind+"_m2", kind+"_m3", "cumulative_"+kind+"_m3"
        row[volume] = row[total] = None
        if not row["issue"]:
            if prior is None:
                row[total] = 0.
            elif not prior["issue"]:
                row[volume] = _volume(prior[area], row[area], length)
                if prior[total] is not None:
                    row[total] = prior[total] + row[volume]
                    if not isfinite(row[total]):
                        raise ValueError("블록 누가 토량이 계산 범위를 초과했습니다")


def _check_slopes(strips):
    # 같은 구간을 차지하는 블록만 대조한다. 동일 측점에 끝나고 시작하는 두 블록은 독립이다.
    for spans in strips.values():
        spans.sort(key=lambda pair: fsum(row["left_m"] + row["right_m"] for row in pair))
        for a, b in pairwise(spans):
            for first, second in zip(a, b):
                high, low = first["design"][-1][0], second["design"][0][0]
                # 두 본체는 원래 평면 다각형으로 이미 검사했다. 공유변 위의 중간점을
                # 측점으로 투영하면서 생긴 수치 차이를 사면 겹침으로 오인하지 않는다.
                if high == first["right_m"] and low == second["left_m"]:
                    continue
                if high > low:
                    raise ValueError(f"블록 {first['block_id']}와 {second['block_id']}의 사면 또는 본체가 겹칩니다")


def calculate(blocks, sections) -> dict:
    """블록마다 안쪽 경계 단면끼리 적산한다. 결측 뒤에는 누가량과 합계를 비운다."""
    try:
        lines = _sections(sections)
        stations = [number(line.station_m, "측점") for line in lines]
        rows, summaries, strips = [], [], defaultdict(list)
        for b, poly in zip(blocks, _blocks(blocks)):
            side = {"slope": b["slope"]} if "slope" in b else {}
            slope = build_edges({"left": side}).left.slope
            corners = _corners(b, poly, lines[0], stations)
            first, last = min(corners)[0], max(corners)[0]
            prior = None
            for i, left, right in _ranges(corners, stations):
                face = "after" if i == first else "before" if i == last else "single"
                row = _row(b, lines[i], left, right, slope, face)
                length = _out(stations[i] - stations[i-1]) if prior else None
                _accumulate(row, prior, length)
                if prior:
                    strips[i].append((prior, row))
                rows.append(row)
                prior = row
            summaries.append(dict(block_id=b["id"], area_m2=poly.area,
                                  quantity_complete=prior["cumulative_cut_m3"] is not None,
                                  cut_m3=prior["cumulative_cut_m3"], fill_m3=prior["cumulative_fill_m3"]))
        _check_slopes(strips)
        complete = all(b["quantity_complete"] for b in summaries)
        return dict(rows=rows, summaries=summaries, quantity_complete=complete,
                    cut_m3=fsum(b["cut_m3"] for b in summaries) if complete else None,
                    fill_m3=fsum(b["fill_m3"] for b in summaries) if complete else None)
    except (OverflowError, GEOSException) as exc:
        raise ValueError("단지 블록의 경계와 수치 범위를 확인하세요") from exc
