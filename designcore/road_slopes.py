"""횡단의 한쪽씩 중심에서 바깥으로 토공선과 사면을 추적한다. 좌측 횡거리는 음수다."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from itertools import pairwise
from math import floor, isclose

from .geometry import number


def fields(data, required, optional=""):
    keys = set(required.split())
    if not isinstance(data, dict) or not keys <= data.keys() <= keys | set(optional.split()):
        raise ValueError(f"필수 항목({required})과 선택 항목({optional})을 확인하세요")


def positive(x, name, *, zero=False):
    v = float(number(x, name))
    if v < 0 or (not zero and not v):
        raise ValueError(f"{name} 값의 부호와 크기를 확인하세요")
    return v


def path(raw, name, *, vertical=False):
    if not isinstance(raw, (tuple, list)) or not raw:
        raise ValueError(f"{name} 정점이 없습니다")
    result = []
    for p in raw:
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            raise ValueError(f"{name} 정점은 거리와 높이 두 값입니다")
        x, z = (float(number(v, name)) for v in p)
        if result and (x < result[-1][0] or x == result[-1][0] and (not vertical or z == result[-1][1])):
            raise ValueError(f"{name} 정점 순서나 중복을 확인하세요")
        result.append((x, z))
    return result


def height(line, x, *, outward=False):
    """선의 유효 폭 밖에서 높이를 만들지 않는다."""
    k = bisect_left(line, x, key=lambda p: p[0])
    if k < len(line) and line[k][0] == x:
        if k+1 < len(line) and line[k+1][0] == x:
            if outward:
                return line[bisect_right(line, x, key=lambda p: p[0])-1][1]
            raise ValueError("단차 바로 위의 교점 높이가 모호합니다")
        return line[k][1]
    if not 0 < k < len(line):
        raise ValueError("횡거리의 지형 또는 암선 피복이 부족합니다")
    a, b = line[k-1], line[k]
    return a[1]+(b[1]-a[1])*(x-a[0])/(b[0]-a[0])


def crossing(line, start, rate):
    """수평/수직 비율에 따라 전진한다. 수직 세그먼트도 매개변수로 교차시킨다."""
    x, z = start
    if x < line[0][0] or x >= line[-1][0]:
        return None
    prev = (x, height(line, x, outward=True))
    diff = (prev[1]-z)*rate
    if diff < -1e-7:
        return None
    for u, v in line:
        if u <= x:
            continue
        now = (v-z)*rate-(u-x)
        if now <= 0:
            q = diff/(diff-now) if diff > 0 else 0.
            hit = prev[0]+q*(u-prev[0])
            return hit, z+(hit-x)/rate
        prev, diff = (u, v), now
    return None


@dataclass(frozen=True)
class Slopes:
    cut_hv: float
    upper_cut_hv: float
    ripping_hv: float
    blasting_hv: float
    rock_min_m: float
    cut_pitch_m: float
    cut_clearance_m: float
    bench: list
    drain_pitch_m: float
    drain: list
    fill_hv: float
    lower_fill_hv: float
    fill_pitch_m: float
    fill_bench: list

    @classmethod
    def read(cls, raw):
        fields(raw, " ".join(cls.__annotations__))
        args = {}
        for name, value in raw.items():
            if name in ("bench", "drain", "fill_bench"):
                pts = path(value, name, vertical=True)
                if pts[0][0] < 0 or pts[-1][0] <= 0:
                    raise ValueError("소단과 배수 구조물의 폭을 확인하세요")
                args[name] = pts
            else:
                args[name] = positive(value, name, zero=name in ("cut_clearance_m", "rock_min_m"))
        ratio = args["drain_pitch_m"]/args["cut_pitch_m"]
        if round(ratio) < 1 or not isclose(ratio, round(ratio), abs_tol=1e-9, rel_tol=0):
            raise ValueError("배수 간격은 절토 소단 높이의 배수여야 합니다")
        return cls(**args)


def extend(points, anchor, relative):
    x, z = anchor
    points.extend((x+dx, z+dz) for dx, dz in relative)


def _cut(g, rocks, fh, start, rules, events):
    out = [start]
    stage = 0
    for _ in range(128):
        x, z = out[-1]
        blast = stage == 0 and rocks and height(rocks[1], x) > z+1e-7
        pitch = rules.drain_pitch_m if blast else rules.cut_pitch_m
        level = pitch*(floor((z-fh+1e-6)/pitch)+1)
        if blast:
            rate = rules.blasting_hv
            hit = crossing(rocks[1], (x, z), rate)
            if hit and hit[1] < fh+level:
                out.append(hit)
                stage = 1
                events.append("발파암 끝")
                continue
            if x+rate*(fh+level-z) > rocks[1][-1][0]:
                raise ValueError("발파암 경계 연장 불가")
        else:
            stage = max(stage, 1)
            rate = rules.ripping_hv
            hit = None
            if stage == 1 and rocks and height(rocks[0], x) > z+1e-7:
                hit = crossing(rocks[0], (x, z), rate)
                if hit and hit[1] <= fh+level and hit[1]-z > rules.rock_min_m:
                    out.append(hit)
                    events.append("리핑암 끝")
                    stage = 2
                    continue
                if not hit:
                    events.append("암선 끝 확인")
            if not hit or hit[1] <= fh+level:
                rate = rules.upper_cut_hv if stage == 3 else rules.cut_hv
                hit = crossing(g, (x, z), rate)
                if not hit:
                    raise ValueError("절토 사면 미교차")
                if hit[1]-z <= rules.cut_pitch_m+rules.cut_clearance_m:
                    out.append(hit)
                    return out
                stage = 3
        toe = x+rate*(fh+level-z), fh+level
        out.append(toe)
        drain = abs(level/rules.drain_pitch_m-round(level/rules.drain_pitch_m)) < 1e-8
        events.append("배수 구조물" if drain else "소단")
        extend(out, toe, rules.drain if drain else rules.bench)
    raise ValueError("절토 사면 반복 한도 초과")


def _bench_hit(g, start, end):
    """지반 위에서 바깥으로 놓는 소단 선분이 지반에 처음 닿는 점."""
    (x, z), (u, v) = start, end
    if u == x:
        level = max([h for p, h in g if p == x] or [height(g, x)])
        return (x, level) if v <= level <= z else None
    marks = [(x, height(g, x, outward=True))]+[p for p in g if x < p[0] <= u]
    if marks[-1][0] < u:
        marks.append((u, height(g, u)))
    gaps = [z+(v-z)*(p-x)/(u-x)-h for p, h in marks]
    for i, gap in enumerate(gaps):
        if gap <= 1e-9:
            if not i or gap >= -1e-9:
                at = marks[i][0]
            else:
                at = marks[i-1][0]+(marks[i][0]-marks[i-1][0])*gaps[i-1]/(gaps[i-1]-gap)
            return at, z+(v-z)*(at-x)/(u-x)
    return None


def _fill(g, start, rules, events):
    out = [start]
    for i in range(128):
        x, z = out[-1]
        rate = rules.lower_fill_hv if i else rules.fill_hv
        hit = crossing(g, (x, z), -rate)
        if not hit:
            raise ValueError("성토 사면 미교차")
        if z-hit[1] <= rules.fill_pitch_m:
            out.append(hit)
            return out
        toe = (x+rules.fill_pitch_m*rate, z-rules.fill_pitch_m)
        out.append(toe)
        events.append("성토 소단")
        bench = []
        extend(bench, toe, rules.fill_bench)
        for point in bench:
            if point == out[-1]:
                continue
            # 소단이 지반에 묻히면 닿은 점이 토공선의 끝이다.
            hit = _bench_hit(g, out[-1], point)
            if hit:
                if hit != out[-1]:
                    out.append(hit)
                return out
            out.append(point)
    raise ValueError("성토 사면 반복 한도 초과")


def _formation(g, surface, grade, depth, rules):
    """포장 및 노상 하단을 연장한 뒤 성토 사면의 첫 교점까지 그린다."""
    edge, top = surface[-1]
    run = depth/(1/rules.fill_hv+grade)
    if run >= rules.fill_pitch_m*rules.fill_hv:
        raise ValueError("노상 하단이 첫 성토 소단을 지납니다")
    line = [(x, z-depth) for x, z in surface[:-1]]
    start = (edge+run, top-run/rules.fill_hv)
    line.append(start)
    if height(g, start[0], outward=True) >= start[1]:
        return line
    slope = _fill(g, (edge, top), rules, [])
    if slope[1][0] < start[0]:
        raise ValueError("성토부 지반이 노상 저면을 여러 번 통과합니다")
    return line+slope[1:]


def side(g, rocks, fh, median, depth, subgrade, spec, rules, *, formation):
    fields(spec, "bands", "structures")
    surface = [(median, fh)]
    if not isinstance(spec["bands"], list) or not spec["bands"]:
        raise ValueError("차도 또는 보도 폭이 필요합니다")
    for band in spec["bands"]:
        fields(band, "kind width_m slope_pct")
        if band["kind"] not in ("lane", "walk", "shoulder", "extension"):
            raise ValueError("차도·보도·길어깨·확장부 유형 확인")
        width = positive(band["width_m"], "구성 폭")
        grade = float(number(band["slope_pct"], "경사"))/100
        edge, top = surface[-1]
        surface.append((edge+width, top+grade*width))
    edge, top = surface[-1]
    if 1/rules.fill_hv+grade <= 0:
        raise ValueError("포장 하부선과 성토 경사를 확인하세요")
    lower = [(x, z-depth) for x, z in surface]
    events = []
    cut = height(g, edge, outward=True) > top
    structures = spec.get("structures", [])
    if not isinstance(structures, list):
        raise ValueError("구조물 목록을 확인하세요")
    for item in structures:
        fields(item, "kind when path")
        if (item["kind"] not in ("L", "U", "curb", "wall", "ditch")
                or item["when"] not in ("always", "cut", "fill")):
            raise ValueError("측구·경계석·옹벽 또는 적용 조건을 확인하세요")
        pts = path(item["path"], "구조물", vertical=True)
        if pts[0][0] < 0 or pts[0] == (0., 0.):
            raise ValueError("구조물 시작점 확인")
        if item["when"] in ("always", "cut" if cut else "fill"):
            extend(lower, lower[-1], pts)
            events.append(item["kind"])
    earth = lower[-1]
    start = earth if events or cut else surface[-1]
    dz = height(g, start[0], outward=True)-start[1]
    # 철거 경계의 수직 단차가 토공선 시작점을 이미 통과하면 그 지점이 사면 끝이다.
    at_edge = [z for x,z in g if x == start[0]]
    if at_edge and min(at_edge) <= start[1] <= max(at_edge):
        dz = 0.
    if abs(dz) < 1e-10:
        face = [start]
    elif dz > 0:
        face = _cut(g, rocks, fh, start, rules, events)
    else:
        face = _fill(g, start, rules, events)
    if start == surface[-1] and start != earth:
        run = min(depth/(1/rules.fill_hv+grade), face[min(1, len(face)-1)][0]-edge)
        lower[-1] = edge+run, top-depth+run*grade
    lower.extend(face[1:])
    result = dict(surface=surface, design=lower, events=events)
    if formation:
        result.update(formation=_formation(g, surface, grade, depth, rules),
                      bottom=_formation(g, surface, grade, depth+subgrade, rules))
    return result
