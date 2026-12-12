"""실좌표를 각 페이지의 용지 좌표로 옮긴다. 사용자 축척은 용지에 맞춰 바꾸지 않는다."""
from bisect import bisect_left, bisect_right
from math import ceil, floor, log10

from shapely import LineString, box

from .civil_sheets_layout import MAX_PAGES, PAPERS, new_page
from .config import InputError
from .field_tasks import _check
from .road_features_model import LABELS, split


def _ticks(a, b, spacing):
    # 1, 2, 5 계열 중 최소 글자 간격을 확보하는 눈금.
    unit = 10.**floor(log10(spacing))
    step = next(x*unit for x in (1, 2, 5, 10) if x*unit >= spacing)
    for i in range(ceil(a/step), floor(b/step)+1):
        yield step*i


def _number(value):
    return "-" if value is None else f"{value:.3f}"


def _table(page, x, y, widths, values, h=7):
    """첫 행이 표 머리다. 각 칸의 중심점에 문자를 둔다."""
    right, base = x+sum(widths), y-h*len(values)
    page.box(x, base, right, y)
    left = x
    for j, w in enumerate(widths):
        if j:
            page.line("GRID", (left, y), (left, base))
        for i, row in enumerate(values):
            page.text(left+w/2, y-(i+.5)*h, row[j], "TITLE" if i == 0 or j == 0 else "NOTE",
                      min(3.6, h*.38))
        left += w
    for i in range(1, len(values)):
        page.line("GRID", (x, y-i*h), (right, y-i*h))


def _legend(page, items):
    layers = {layer for layer, _ in page.lines}
    shown = [(layer, text) for layer, text in items if layer in layers]
    for i, (layer, text) in enumerate(shown):
        x = 20+58*i
        page.line(layer, (x, 50), (x+10, 50))
        page.text(x+29, 50, text, layer)


# 같은 크기의 기호를 두 도면에서 공통으로 사용한다.
_SYMBOLS = {
    "curb_top": [(-1, -.8), (0, 1), (1, -.8), (-1, -.8)],
    "curb_bottom": [(-1, .8), (0, -1), (1, .8), (-1, .8)],
    "edge": [(-1, 1), (1, 1), (1, -1), (-1, -1), (-1, 1)],
    "ditch": [(-1, 1), (-1, -1), (1, -1), (1, 1)],
    "break": [(-1, 0), (0, 1), (1, 0), (0, -1), (-1, 0)],
}


def _symbol(page, kind, x, y):
    page.line("FEATURE", *((x+1.45*u, y+1.45*v) for u, v in _SYMBOLS[kind]))


def _key(page, kinds):
    names = [k for k in LABELS if k in kinds]
    for i, kind in enumerate(names):
        x = page.width/2 + (i-(len(names)-1)/2)*48
        _symbol(page, kind, x-14, page.height-29.5)
        page.text(x+3, page.height-29.5, LABELS[kind], "FEATURE", 2.5)


def _tiles(a, b, length):
    # 인접 도면에 5%를 겹치고, 실제 범위를 가운데 둔다.
    step = length*.95
    count = max(1, 1+ceil((b-a-length)/step))
    if count > MAX_PAGES:
        raise InputError("평면도가 100장을 넘습니다. 용지와 축척 분모를 확인하세요")
    edge = (a+b-length-(count-1)*step)/2
    return [edge+i*step for i in range(count)]


def _clip(line, area):
    if area.covers(line):
        return [list(line.coords)]
    piece = area.intersection(line)
    return [list(part.coords) for part in getattr(piece, "geoms", (piece,))
            if not part.is_empty and part.geom_type == "LineString"]


def _place_station(page, name, line, xy, occupied, limits):
    """진행 방향 오른쪽 횡단 끝점, 왼쪽 끝점 순서로 빈 자리를 찾는다."""
    a, b = (xy(*point) for point in line)
    left, base, right, top = limits
    half = 1.1*len(name)+1
    for start, end in ((a, b), (b, a)):
        dx, dy = end[0]-start[0], end[1]-start[1]
        x, y = end
        if abs(dx) >= abs(dy):
            x += (half+1) * (1 if dx > 0 else -1)
        else:
            y += 4 * (1 if dy > 0 else -1)
        if (left+half < x < right-half and base+2 < y < top-2
                and not any(abs(x-u) < half+w and abs(y-v) < 5 for u, v, w in occupied)):
            page.text(x, y, name, "STATION", 2.5)
            occupied.append((x, y, half))
            return True
    return False


def draw_plans(pages, cfg, axis, spans, rows, groups, warnings, cancel):
    w, h = PAPERS[cfg["plan_paper"]]
    scale = cfg["plan_scale"]
    s = 1000/scale
    left, base, right, top = 42, 68, w-122, h-36
    width, height = (right-left)/s, (top-base)/s
    points = [*axis, *(point for line in spans for point in line)]
    layers = [("AXIS", LineString(axis)), *(("STATION", LineString(line)) for line in spans)]
    approved = []
    for group in groups:
        line = [(r["easting_m"], r["northing_m"]) for r in group]
        points.extend(line)
        approved.extend(group)
        if len(line) > 1:
            layers.append(("FEATURE", LineString(line)))
    xs, ys = zip(*points)
    east = _tiles(min(xs), max(xs), width)
    north = _tiles(min(ys), max(ys), height)
    for j, n in enumerate(reversed(north), 1):
        for i, e in enumerate(east, 1):
            _check(cancel)
            area = box(e, n, e+width, n+height)
            lines = [(k, pts) for k, geom in layers for pts in _clip(geom, area)]
            if not lines:
                continue
            page = new_page(pages, "plan", cfg)
            page.register("", e, n, left, base, scale, scale)

            def xy(x, y):
                return left+(x-e)*s, base+(y-n)*s

            page.box(left, base, right, top)
            for x in _ticks(e, e+width, 35/s):
                u = xy(x, n)[0]
                page.line("GRID", (u, base), (u, base+3))
                page.text(u, base-5, f"E {x:.2f}", h=2.4)
            for y in _ticks(n, n+height, 32/s):
                v = xy(e, y)[1]
                page.line("GRID", (left, v), (left+3, v))
                page.text(26, v, f"N {y:.2f}", h=2.4)
            for key, line in lines:
                page.line(key, *(xy(*point) for point in line))
            kinds = set()
            for p in approved:
                x, y = p["easting_m"], p["northing_m"]
                if e <= x <= e+width and n <= y <= n+height:
                    _symbol(page, p["kind"], *xy(x, y))
                    kinds.add(p["kind"])
            _key(page, kinds)
            labels, visible = [], []
            for row, span in zip(rows, spans):
                x, y = row["center_easting_m"], row["center_northing_m"]
                if e <= x <= e+width and n <= y <= n+height:
                    page.mark(*xy(x, y), "AXIS")
                    visible.append([row["station"], _number(row["station_m"]), _number(row["center_elevation_m"])])
                    _place_station(page, row["station"], span, xy, labels, (left, base, right, top))
            if len(labels) != len(visible):
                warnings.append(f"{page.name} 겹칠 수 있는 측점명 {len(visible)-len(labels)}개는 평면에서 생략했습니다")
            center = w-66
            page.text(center, top-3, f"측점 일람   /   {len(visible)}곳", "TITLE", 3.6)
            limit = int((top-base-30)/7)-1
            _table(page, center-47, top-11, (35, 31, 28), [["측점", "누가거리", "지반고"], *visible[:limit]])
            if len(visible) > limit:
                page.text(center, base+12, "이후 측점은 종단면도와 levels.csv 참조")
            page.text(center, base, f"구역  {j}행 {i}열    /    {len(north)}행 {len(east)}열", "TITLE")
            page.text(center, 50, f"도북 기준     1:{scale}")
            page.line("AXIS", (w-26, 46), (w-26, 55))
            page.line("AXIS", (w-28, 51), (w-26, 55), (w-24, 51))
            page.text(w-26, 59, "N", "TITLE")
            _legend(page, [("AXIS", "중심선"), ("STATION", "횡단 위치"), ("FEATURE", "승인 지형지물")])


def _window(points, a, b):
    """구간 끝에서만 선분을 잘라 인접 종단 도면의 접속점이 같은 높이가 되게 한다."""
    i = bisect_left(points, a, key=lambda p: p[0])
    j = bisect_right(points, b, key=lambda p: p[0])
    part = points[i:j]
    for index, x, first in ((i, a, True), (j, b, False)):
        if 0 < index < len(points):
            x0, z0 = points[index-1]
            x1, z1 = points[index]
            if x0 < x < x1 and z0 is not None and z1 is not None:
                point = (x, z0+(z1-z0)*(x-x0)/(x1-x0))
                if first:
                    part.insert(0, point)
                else:
                    part.append(point)
    return part


def _trace(page, layer, data, xy):
    run = []
    for x, z in [*data, (None, None)]:
        if z is not None:
            run.append(xy(x, z))
        elif run:
            if len(run) == 1:
                page.mark(*run[0], layer)
            else:
                page.line(layer, *run)
            run = []


def _elevation_grid(page, left, base, right, top, heights, sy, label_x):
    """자료 가운데에 세로축을 맞추되 고정 축척과 표고 원점을 보존한다."""
    low, high = min(heights, default=0.), max(heights, default=0.)
    if (high-low)*sy > top-base-4+1e-8:
        raise InputError(f"{page.name}의 높이가 도곽을 벗어납니다. 세로 축척 분모나 용지를 키우세요")
    zero = (low+high-(top-base)/sy)/2
    page.box(left, base, right, top)
    if heights:
        for z in _ticks(zero, zero+(top-base)/sy, 15/sy):
            y = base+(z-zero)*sy
            page.line("GRID", (left, y), (right, y))
            page.text(label_x, y, f"{z:.2f}", "LEVEL", 2.5)
    return zero


def _ranges(first, last, width, rows, count):
    start, i = first, 0
    while True:
        end = min(last, start+width)
        j = bisect_right(rows, end, key=lambda r: r["station_m"])
        if j-i > count:
            j = i+count
            end = (rows[j-1]["station_m"] + rows[j]["station_m"])/2
        yield start, end, rows[i:j]
        if end >= last:
            break
        start, i = end, j


def draw_profiles(pages, cfg, profile, design, summary, cancel):
    w, h = PAPERS[cfg["profile_paper"]]
    sx, sy = 1000/cfg["profile_scale"], 1000/cfg["vertical_scale"]
    left, base, right, top = 44, 77+(h*.19), w-32, h-46
    span = (right-left-8)/sx
    limit = int((w-78)/26)
    for a, b, rows in _ranges(profile[0][0], profile[-1][0], span, summary, limit):
        _check(cancel)
        page = new_page(pages, "profile", cfg)
        ground, plan = _window(profile, a, b), _window(design, a, b)
        heights = [z for _, z in ground+plan if z is not None]
        origin = _elevation_grid(page, left, base, right, top, heights, sy, 27)
        x0 = left+(right-left-(b-a)*sx)/2
        page.register("", a, origin, x0, base, cfg["profile_scale"], cfg["vertical_scale"])

        def xy(x, y):
            return x0+(x-a)*sx, base+(y-origin)*sy

        page.text(w/2, h-34, f"중심선 종단   /   누가거리  {a:.3f} ~ {b:.3f} m", "TITLE", 4.)
        for x in _ticks(a, b, 30/sx):
            u, _ = xy(x, origin)
            page.line("GRID", (u, base), (u, top))
            page.text(u, base-5, f"{x:.3f}", "LEVEL", 2.5)
        _trace(page, "GROUND", ground, xy)
        _trace(page, "DESIGN", plan, xy)
        for row in rows:
            if row["ground_m"] is not None:
                page.mark(*xy(row["station_m"], row["ground_m"]), "STATION")
        if not heights:
            page.text(w/2, (base+top)/2, "해당 구간에 산정된 표고 없음", "NOTE", 4)
        labels = [("측점", "station"), ("누가거리", "station_m"), ("지반고", "ground_m"),
                  ("계획고", "design_m"), ("절토고", "cut_m"), ("성토고", "fill_m")]
        if rows:
            table = [[name, *[r[key] if key == "station" else _number(r[key]) for r in rows]]
                     for name, key in labels]
            _table(page, 24, base-15, [30]+[(w-78)/len(rows)]*len(rows), table, h*.19/6)
        _legend(page, [("GROUND", "지반고"), ("STATION", "횡단 측점"), ("DESIGN", "중심 계획고")])
        page.text(w-103, 50, "절토고 = 지반고 - 계획고의 양수 부분     /     미산정은 - 표시")


def _section_groups(rows, sections, features, summary, h, cfg):
    # 허용 장수 안에서 높이에 따라 한 장의 단면 수만 줄인다.
    sy = 1000/cfg["section_scale"]
    batch = []
    available = h-91
    for row, value in zip(rows, summary, strict=True):
        name = row["station"]
        data = [(p["offset_m"], p["elevation_m"]) for p in sections[name]]
        heights = [z for _, z in data] + [p["elevation_m"] for p in features[name]]
        if value["design_m"] is not None:
            heights.append(value["design_m"])
        need = max(48., (max(heights, default=0)-min(heights, default=0))*sy + 25)
        if need > available:
            raise InputError(f"{name} 횡단 높이가 용지를 초과합니다. 횡단 축척 분모를 키우세요")
        if len(batch) == cfg["per_sheet"] or sum(part[0] for part in batch)+need > available:
            yield batch
            batch = []
        batch.append((need, row, value, data, heights))
    yield batch


def draw_sections(pages, cfg, rows, sections, features, summary, gap, cancel):
    w, h = PAPERS[cfg["section_paper"]]
    scale = cfg["section_scale"]
    s = 1000/scale
    left, right = 114., w-25
    for batch in _section_groups(rows, sections, features, summary, h, cfg):
        _check(cancel)
        page = new_page(pages, "sections", cfg)
        _key(page, {p["kind"] for _, r, *_ in batch for p in features[r["station"]]})
        margin = (h-91-sum(part[0] for part in batch))/len(batch)
        bottom = 55.
        for needed, row, values, data, heights in batch:
            name = row["station"]
            base, top = bottom+11, bottom+needed+margin-9
            a, b = -row["left_m"], row["right_m"]
            if (b-a)*s > right-left-4:
                raise InputError(f"{name} 횡단 폭이 용지를 초과합니다. 횡단 축척 분모나 용지를 키우세요")
            origin = _elevation_grid(page, left, base, right, top, heights, s, 98)
            x0 = (left+right-(a+b)*s)/2
            page.register(name, 0., origin, x0, base, scale, scale)

            def xy(x, y):
                return x0+x*s, base+(y-origin)*s

            page.line("STATION", (x0, base), (x0, top))
            for off in _ticks(a, b, 23/s):
                x = x0+off*s
                page.line("GRID", (x, base), (x, base+2))
                page.text(x, base-5, f"{off:+.2f}" if off else "CL", "STATION", 2.5)
            for run in split(data, gap):
                _trace(page, "GROUND", run, xy)
            if not data:
                page.text(left+38, (base+top)/2, "횡단 지반선 없음", "NOTE")
            if values["design_m"] is not None:
                x, y = xy(0., values["design_m"])
                page.line("DESIGN", (x-3, y), (x+3, y))
                page.mark(x, y, "DESIGN", 1.5)
            for point in features[name]:
                _symbol(page, point["kind"], *xy(point["offset_m"], point["elevation_m"]))
            middle = (base+top)/2
            page.text(49, middle+14, name, "TITLE", 4.)
            for i, (title, key) in enumerate((("누가거리", "station_m"), ("중심 지반고", "ground_m"),
                                             ("중심 계획고", "design_m"))):
                page.text(32, middle+5-i*6, title)
                page.text(65, middle+5-i*6, _number(values[key]))
            page.text(49, middle-15, f"승인 지형지물  {len(features[name])}점", "FEATURE", 2.5)
            bottom += needed+margin
            if bottom < h-37:
                page.line("GRID", (16, bottom), (w-16, bottom))
        _legend(page, [("GROUND", "지반고"), ("DESIGN", "중심 계획고"), ("FEATURE", "승인 지형지물")])
        page.text(w-100, 50, "진행 방향 기준    좌(-)   CL   우(+)      /      아래 측점부터 시작")
