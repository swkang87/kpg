"""횡단 중심과 종단 계획선을 같은 누가거리 축에 그린다. 수치표의 열만 등간격이다."""
from bisect import bisect_left, bisect_right
from fractions import Fraction
from itertools import groupby, pairwise
from math import ceil, floor, sqrt
from operator import itemgetter

from designcore.road import build_profile

from .civil_sheets_layout import new_page
from . import ground_quality
from .config import InputError
from .sheet_drawing import FACES, _number

_LEFT = 53
_BOTTOM = 146
_TABLE = 130
_ROWS = (("단면 번호", "TITLE"), ("누가거리", "STATION"), ("구간거리", "NOTE"),
         ("평면 측선", "NOTE"), ("평면 반경", "NOTE"), ("지반고 GH", "GROUND"),
         ("계획고 FH", "DESIGN"), ("절토고", "NOTE"), ("성토고", "NOTE"))


def _vertical(points):
    """종곡선 시종점, 교점 위치와 최고·최저점을 포함한다. VPI 표고는 접선의 표고다."""
    # 계산기의 십진 좌표와 같게 계산해 45.7 - 4.4 m 같은 접점이 이웃 구간으로 넘어가지 않게 한다.
    nodes = [(Fraction(str(p["station_m"])), Fraction(str(p["elevation_m"]))) for p in points]
    grades = [(z2-z1)/(s2-s1) for (s1, z1), (s2, z2) in pairwise(nodes)]
    breaks, vpis = set(), []
    for i, p in enumerate(points[1:-1], 1):
        s, length = p["station_m"], p.get("curve_length_m", 0)
        half = Fraction(str(length))/2
        start, end = nodes[i][0]-half, nodes[i][0]+half
        g, h = grades[i-1:i+1]
        if not length and g == h:
            continue
        breaks.update((float(start), float(s), float(end)))
        if length and g*h < 0:
            breaks.add(float(start - 2*half*g/(h-g)))
        vpis.append((float(start), float(end), f"VPI {i}    STA {s:.3f}    접선고 {p['elevation_m']:.3f}",
                     f"VCL {length:.3f} m    진입 {float(g):+.3%}    진출 {float(h):+.3%}"))
    return sorted(breaks), vpis, list(map(float, grades))


def _cuts(breaks, start, end):
    return [start, *breaks[bisect_right(breaks, start):bisect_left(breaks, end)], end]


def _segment(profile, breaks, start, end, mm):
    """각 구간은 직선 또는 이차식이다. 분할 수의 제곱에 반비례하는 현 중앙 오차를 0.02 mm 이하로 둔다."""
    cuts = _cuts(breaks, start, end)
    samples = []
    for a, b in pairwise(cuts):
        sag = abs(profile.at(a+(b-a)/2) - (profile.at(a)+profile.at(b))/2)
        count = max(1, ceil(sqrt(sag*mm/.02)))
        if count > 10000:
            raise InputError("종곡선이 너무 큽니다. 종단 축척을 확인하세요")
        for j in range(count):
            s = a+(b-a)*(j/count)
            samples.append((s, profile.at(s)))
    return samples + [(end, profile.at(end))]


def _radius(line, axis):
    if axis in getattr(line, "corner_stations", ()):
        return "절점"
    for curve in line.curves:
        if curve.bc_m <= axis <= curve.ec_m:
            side = "좌" if curve.direction == "left" else "우"
            return side + " " + _number(curve.radius_m, 3).rstrip("0").rstrip(".")
        if hasattr(curve, "ts_m") and curve.ts_m <= axis <= curve.st_m:
            return "완화"
    return "직선"


def _column(row, line):
    gh, fh = row["ground_z_m"], row["design_z_m"]
    cut = fill = "미산정"
    if gh is not None:
        cut = _number(max(gh-fh, 0), 3)
        fill = _number(max(fh-gh, 0), 3)
    return ((row["sheet_id"]+" "+FACES[row["face"]]).strip(), _number(row["station_m"], 3),
            "-" if row["length_m"] is None else _number(row["length_m"], 3),
            _number(row["axis_station_m"], 3), _radius(line, row["axis_station_m"]),
            _number(gh, 3) + ("*" if ground_quality.center_flagged(row) else ""), _number(fh, 3), cut, fill)


def _table(page, rows, line, x):
    right = page.width-15
    step = (right-_LEFT)/len(rows)
    page.box(15, _TABLE-8*len(_ROWS), right, _TABLE, "FRAME")
    for j, (name, layer) in enumerate(_ROWS):
        y = _TABLE-8*j
        page.text(34, y-4, name, layer, 2.8)
        if j:
            page.line("FRAME" if j in (5, 7) else "GRID", (15, y), (right, y))
    for i, row in enumerate(rows):
        u = _LEFT+i*step
        page.line("FRAME" if not i else "GRID", (u, _TABLE-8*len(_ROWS)), (u, _TABLE))
        u += step/2
        # 근접 측점과 같은 측점 직전·직후는 표의 열만 벌리고 실제 측점에 지시선을 연결한다.
        s = x(row["station_m"])
        page.line("GRID", (u, _TABLE), (u, _TABLE+2), (s, _BOTTOM-2), (s, _BOTTOM))
        for j, ((_, layer), value) in enumerate(zip(_ROWS, _column(row, line), strict=True)):
            size = min(2.7, (step-2)/(.75*len(value)+1))
            if size < 1.8:
                raise InputError("종단 수치표에 긴 값이 있습니다. 용지를 키우거나 구간을 나눠 주세요")
            page.text(u, _TABLE-8*j-4, value, layer, size)
    page.text(page.width/2, 51, "단위 m    |    지반고와 계획고는 도로 중심 기준    |    "
              "절토고·성토고는 포장 상면과의 차이이며 토공선 기준 단면적과 다릅니다."
              + ("    |    * 보간 또는 의심 지면" if any(map(ground_quality.center_flagged, rows)) else ""), "NOTE", 2.6)


def _header(page, a, b, labels, grade):
    top = page.height-33
    page.text(65, top, f"STA  {a:.3f}   ~   {b:.3f}", "TITLE", 3.5)
    page.text(page.width/2, top, "도로 중심 종단", "TITLE", 4.2)
    for u, title, layer in ((page.width-99, "지반선 GH", "GROUND"),
                            (page.width-48, "계획선 FH", "DESIGN")):
        page.line(layer, (u-14, top), (u, top))
        page.text(u+18, top, title, layer, 2.8)
    page.box(15, top-23, page.width-15, top-7)
    if not labels:
        page.text(page.width/2, top-15, f"접선 종단경사   {grade:+.3%}", "TITLE", 3)
    for i, (_, _, first, second) in enumerate(labels):
        w = (page.width-30)/len(labels)
        u = 15+i*w
        if i:
            page.line("GRID", (u, top-23), (u, top-7))
        page.text(u+w/2, top-11.5, first, "TITLE", 2.8)
        page.text(u+w/2, top-18.5, second, "FEATURE", 2.6)


def _plot(page, rows, samples, cfg, line, low, high, labels):
    right, top = page.width-15, page.height-62
    sx, sy = cfg["profile_scale_x"], cfg["profile_scale_y"]
    a, b = rows[0]["station_m"], rows[-1]["station_m"]
    ox = (right+_LEFT-(b-a)*1000/sx)/2
    oy = (top+_BOTTOM-(high-low)*1000/sy)/2

    def x(s):
        return ox+(s-a)*1000/sx

    def y(z):
        return oy+(z-low)*1000/sy

    page.box(_LEFT, _BOTTOM, right, top)
    # 종곡선 구간만 별도로 표시한다. 앞뒤 도면으로 넘어가면 그 쪽의 끝표시는 그리지 않는다.
    for start, end, _, _ in labels:
        if min(b, end) > max(a, start):
            page.line("FEATURE", (x(max(a, start)), top+3), (x(min(b, end)), top+3))
            for s in (start, end):
                if a <= s <= b:
                    page.line("FEATURE", (x(s), top+1.5), (x(s), top+4.5))

    # 1, 2, 5 계열의 표고 눈금. 도면에서 눈금 간격이 최소 9 mm가 되게 한다.
    step = next(10.**power*k for power in range(-3, 8) for k in (1, 2, 5)
                if 10.**power*k*1000/sy >= 9)
    for j in range(ceil((low+(_BOTTOM+2-oy)*sy/1000)/step),
                   floor((low+(top-2-oy)*sy/1000)/step)+1):
        v = y(j*step)
        page.line("GRID", (_LEFT, v), (right, v))
        page.text(37, v, f"{j*step:.3f}".rstrip("0").rstrip("."), "STATION", 2.6)
    for station in dict.fromkeys(r["station_m"] for r in rows):
        page.line("GRID", (x(station), _BOTTOM), (x(station), top))
    for start, end in pairwise(rows):
        if (start["station_m"] != end["station_m"] and start["ground_z_m"] is not None
                and end["ground_z_m"] is not None):
            page.line("GROUND", (x(start["station_m"]), y(start["ground_z_m"])),
                      (x(end["station_m"]), y(end["ground_z_m"])))
    page.line("DESIGN", *((x(s), y(z)) for s, z in samples))
    for row in rows:
        s, z = row["station_m"], row["design_z_m"]
        u, v = x(s), y(z)
        if row["ground_z_m"] is not None:
            page.mark(u, y(row["ground_z_m"]), "GROUND", 1)
        page.box(u-.8, v-.8, u+.8, v+.8, "DESIGN")
        page.register(row["sheet_id"], s, z, u, v, sx, sy)
    _table(page, rows, line, x)


def build(rows, project, line, cfg, issues):
    """연속 도면은 경계 측점 전체를 공유한다. 한 구간도 안 들어가면 축척을 바꾸지 않고 중단한다."""
    profile = build_profile(project["profile"])
    cuts, vpis, grades = _vertical(project["profile"])
    for row in rows:
        if profile.at(row["station_m"]) != row["design_z_m"]:
            raise InputError(f'{row["sheet_id"]} 횡단 계획고와 종단 계획고가 다릅니다')
        if row["ground_z_m"] is None:
            issues.append(f'{row["sheet_id"]} 중심 지반고 미산정으로 종단 지반선 연결 보류')
    groups = [(s, list(items)) for s, items in groupby(rows, itemgetter("station_m"))]
    if len(groups) < 2 or any(a[0] >= b[0] for a, b in pairwise(groups)):
        raise InputError("종단면도는 누가거리가 증가하는 측점 두 곳 이상이 필요합니다")
    pages = []
    first = 0
    while first < len(groups)-1:
        page = new_page(pages, "profile", cfg)
        a, initial = groups[first]
        part = list(initial)
        samples = [(a, part[0]["design_z_m"])]
        levels = [r["ground_z_m"] for r in part if r["ground_z_m"] is not None] + [samples[0][1]]
        low, high = min(levels), max(levels)
        # 마지막 장에 짧은 꼬리 구간만 남지 않도록 남은 연장을 고르게 나눈 측점부터 검토한다.
        span = (page.width-_LEFT-25)*cfg["profile_scale_x"]/1000
        remaining = groups[-1][0]-a
        count = ceil(remaining/span)
        target = a + remaining/count
        last = first
        for i in range(first+1, len(groups)):
            b, more = groups[i]
            previous = groups[i-1][0]
            if (count > 1 and b-target > target-previous and
                    groups[-1][0]-previous <= (count-1)*span):
                break
            if b-a > span or (len(part)+len(more))*21 > page.width-_LEFT-15:
                break
            labels = [p for p in vpis if p[0] <= b and p[1] >= a]
            if len(labels)*116 > page.width-30:
                break
            segment = _segment(profile, cuts, groups[i-1][0], b, 1000/cfg["profile_scale_y"])
            levels = [r["ground_z_m"] for r in more if r["ground_z_m"] is not None]
            levels.extend(z for _, z in segment)
            lo, hi = min(low, *levels), max(high, *levels)
            if (hi-lo)*1000/cfg["profile_scale_y"] > page.height-72-_BOTTOM:
                break
            low, high, last = lo, hi, i
            samples.extend(segment[1:])
            part.extend(more)
            summary = labels
        if last == first:
            raise InputError(f"STA {a:.3f}부터 다음 측점까지 종단면도에 담을 수 없습니다. "
                             "용지나 축척 분모를 키우거나 중간 측점을 지정하세요")
        grade = grades[bisect_right([p["station_m"] for p in project["profile"][1:-1]], a)]
        _header(page, a, groups[last][0], summary, grade)
        _plot(page, part, samples, cfg, line, low, high, summary)
        first = last
    return pages


class Signature:
    """판 비교용 종단. 도면 축척에 따라 달라지는 현 분할과 무관하게 구간의 이차식을 비교한다."""

    def __init__(self, project):
        self.profile = build_profile(project["profile"])
        self.breaks = _vertical(project["profile"])[0]

    def span_signature(self, a, b):
        if a == b:
            return []
        if a > b:
            raise InputError("종단 구간의 시종점이 뒤바뀌었습니다")
        # 양 끝의 표고가 일치해도 중간 종곡선은 다를 수 있어 각 이차식의 세 점을 모두 남긴다.
        samples = [[a, self.profile.at(a)]]
        for start, end in pairwise(_cuts(self.breaks, a, b)):
            mid = start+(end-start)/2
            samples.extend(([mid, self.profile.at(mid)], [end, self.profile.at(end)]))
        return samples
