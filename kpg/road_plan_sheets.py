"""설계 측점 구간별 도북 상향 계획평면도. 실제 좌표를 회전하거나 축척을 바꾸지 않는다."""
from math import dist, floor, log10

from shapely import LineString, STRtree, box

from .civil_sheets_layout import PAPERS, new_page
from .civil_sheets_views import _ticks
from .config import InputError
from .sheet_drawing import _estimate, _number


_LAYERS = {"left_toe": "GROUND", "right_toe": "GROUND", "left_edge": "DESIGN",
           "right_edge": "DESIGN", "axis": "AXIS"}


def _span(station):
    """횡단선은 좌우 각각 폭 끝 또는 확인된 사면 끝 중 먼 곳까지 그린다."""
    center = station["center"]
    for side in ("left", "right"):
        points = [station[side+key] for key in ("_edge", "_toe")]
        yield max((p for p in points if p is not None), key=lambda p: dist(center, p), default=center)


def _windows(rows, geometry, width, height, limit):
    """인접 장은 경계 측점을 공유한다. 같은 측점의 직전·직후는 함께 둔다."""
    stations, segments = geometry["stations"], geometry["segments"]
    start = 0
    while start < len(rows):
        end = start
        x0 = y0 = float("inf")
        x1 = y1 = -float("inf")
        for i in range(start, min(start+limit, len(rows))):
            points = [stations[i]["center"], *_span(stations[i])]
            if i > start:
                for key in _LAYERS:
                    points.extend(segments[i-1][key])
            xs, ys = zip(*points)
            x0, x1 = min(x0, min(xs)), max(x1, max(xs))
            y0, y1 = min(y0, min(ys)), max(y1, max(ys))
            if x1-x0 > width or y1-y0 > height:
                break
            if rows[i]["face"] != "before":
                end = i+1
                center = ((x0+x1)/2, (y0+y1)/2)
        boundary = end-2 if end > start and rows[end-1]["face"] == "after" else end-1
        if end < len(rows) and boundary <= start:
            raise InputError(f'{rows[start]["sheet_label"]} 인접 구간이 평면도 한 장보다 큽니다. '
                             '더 큰 용지 또는 큰 축척 분모를 지정하세요')
        yield start, end, center
        if end == len(rows):
            return
        start = boundary


def _metres(x):
    return _number(x, 3).rstrip("0").rstrip(".")


def _heading(page, scale, first, last):
    """범례와 실물 축척 확인용 막대, 도북 화살표."""
    w, y = page.width, page.height-34
    page.text(62, y, f"STA   {_metres(first)}  ~  {_metres(last)} m", "TITLE", 3.3)
    for i, (layer, label) in enumerate((("AXIS", "중심선"), ("DESIGN", "도로 폭 끝"),
                                       ("GROUND", "사면 끝"), ("STATION", "횡단선"))):
        x = 115+i*45
        page.line(layer, (x, y), (x+12, y))
        page.text(x+25, y, label, layer)
    x, y = w-99, y-4
    page.line("AXIS", (x, y-8), (x, y+4), (x-3, y-5), (x, y-3), (x+3, y-5), (x, y+4))
    page.text(x, y+8, "N", "TITLE", 3.4)
    unit = 10**floor(log10(.01*scale))
    step = max(k*unit for k in (1, 2, 5) if k*unit <= .01*scale)
    x = w-82
    for i in range(5):
        u = x+i*step*1000/scale
        page.line("TITLE", (u, y-2), (u, y+2))
        if i in (0, 2, 4):
            page.text(u, y-6, f"{i*step:g}", h=2.5)
    page.line("TITLE", (x, y), (u, y))
    page.text((x+u)/2, y+6, "거리  (m)", "TITLE", 2.6)
    page.text(w-30, y, f"1:{scale}", "TITLE", 3.2)


def _table(page, rows, stations):
    x, y = page.width-112, page.height-56
    page.text(x+48, y, "측점별 도로 폭과 사면 끝   (m)", "TITLE", 3.5)
    values = [["단면", "측점", "좌폭", "우폭", "좌측 끝", "우측 끝"]]
    for row, st in zip(rows, stations, strict=True):
        # 같은 자릿수로 반올림된 측점의 구분 번호는 첫 열에 별도로 둔다.
        label = row["sheet_label"].removeprefix("STA ").removesuffix(f' ({row["sheet_id"]})')
        values.append([row["sheet_id"], label,
                       *[_number(row[k+"_width_m"], 3) for k in ("left", "right")],
                       *["-" if st[k] is None else _number(st[k], 3)
                         for k in ("left_toe_m", "right_toe_m")]])
    y -= 6
    height = min(10., (y-70)/len(values))
    for i, fields in enumerate(values):
        left = x
        for j, (width, value) in enumerate(zip((13, 24, 13, 13, 17, 17), fields, strict=True)):
            if not i:
                page.line("GRID", (left, y), (left, y-height*len(values)))
            size = min(2.7, (width-1.5)/_estimate(value))
            if size < 1.8:
                raise InputError(f"평면도 수치표의 '{value}' 문자가 너무 깁니다")
            page.text(left+width/2, y-(i+.5)*height, value, "TITLE" if not i or not j else "NOTE", size)
            left += width
        page.line("GRID", (x, y-height*i), (left, y-height*i))
    page.line("GRID", (left, y), (left, y-height*len(values)), (x, y-height*len(values)))
    page.text(x+48, 62, "좌우는 진행 방향 기준   /   사면 끝은 중심선 기준 횡거리", h=2.5)
    page.text(x+48, 53, "왼쪽 음수   ·   오른쪽 양수   ·   빈 사면 끝은 - 표시", h=2.5)


def _labels(page, labels, occupied, limits, issues):
    """좌우 횡단선의 연장선에서 먼저 빈 곳을 찾고, 불가능하면 표에 남긴다."""
    parked = []
    xmin, ymin, xmax, ymax = limits.bounds
    for row, center, ends in labels:
        text = row["sheet_label"]
        half = 1.25*_estimate(text)+.9
        for reach in (6, 13, 22, 32):
            for end in ends:
                length = dist(center, end)
                if not length:
                    continue
                dx, dy = ((b-a)/length for a, b in zip(center, end))
                r = reach + half*abs(dx)
                u, v = end[0]+r*dx, end[1]+r*dy
                u = min(max(u, xmin+half), xmax-half)
                v = min(max(v, ymin+2.2), ymax-2.2)
                rect = box(u-half, v-2.2, u+half, v+2.2)
                if not limits.covers(rect) or len(occupied.query(rect, predicate="intersects")):
                    continue
                leader = LineString([end, (u, v)]).difference(rect)
                if leader.length < 1.0:
                    continue
                if any(item.intersects(rect) or item.intersects(leader) for item in parked):
                    continue
                page.line("STATION", *leader.coords)
                page.text(u, v, text, "STATION", 2.5)
                parked.extend((rect, leader))
                break
            else:
                continue
            break
        else:
            issues.append(f"{page.name}의 {text} 지시선이 겹쳐 측점명을 옆 표에만 표시했습니다")
    return parked


def build(rows, geometry, cfg, issues):
    w, h = PAPERS[cfg["plan_paper"]]
    scale = cfg["plan_scale"]
    mm = 1000/scale
    left, base, right, top = 43, 66, w-120, h-43
    width, height = right-left, top-base
    pages = []
    windows = _windows(rows, geometry, (width-10)/mm, (height-10)/mm, int((h-132)/7)-1)
    for start, end, (e, n) in windows:
        page = new_page(pages, "plan", cfg)
        part = rows[start:end]
        stations = geometry["stations"][start:end]
        _heading(page, scale, part[0]["station_m"], part[-1]["station_m"])
        _table(page, part, stations)
        page.box(left, base, right, top)

        def xy(p):
            return (left+right)/2 + (p[0]-e)*mm, (base+top)/2 + (p[1]-n)*mm

        labels = []
        for row, st in zip(part, stations, strict=True):
            center = xy(st["center"])
            page.register(row["sheet_id"], *st["center"], *center, scale, scale)
            ends = list(map(xy, _span(st)))
            if row["face"] != "before":
                ends.reverse()
            labels.append((row, center, ends))
            page.line("STATION", *ends)
            page.mark(*center, "AXIS", .8)
        for segment in geometry["segments"][start:end-1]:
            for key, layer in _LAYERS.items():
                if segment[key]:
                    page.line(layer, *map(xy, segment[key]))
        # 격자 십자와 도면 요소가 겹치지 않도록 장별로 빈 위치만 사용한다.
        occupied = STRtree([LineString(points) for _, points in page.lines])
        parked = _labels(page, labels, occupied, box(left+1, base+1, right-1, top-1), issues)
        east = list(_ticks(e-width/2/mm, e+width/2/mm, 35/mm))
        north = list(_ticks(n-height/2/mm, n+height/2/mm, 30/mm))
        for x in east:
            u = xy((x, n))[0]
            page.line("GRID", (u, base), (u, base+2))
            page.text(u, base-5, f"E {_metres(x)}", h=2.4)
        for y in north:
            v = xy((e, y))[1]
            page.line("GRID", (left, v), (left+2, v))
            page.text(28, v, f"N {_metres(y)}", h=2.4)
            for x in east:
                u = xy((x, y))[0]
                rect = box(u-2, v-2, u+2, v+2)
                if not len(occupied.query(rect, predicate="intersects")) and not any(p.intersects(rect) for p in parked):
                    page.mark(u, v, "GRID", 1.5)
        page.text((left+right)/2, 51, "도북 기준   /   E 동쪽 · N 북쪽   /   인접 장 경계의 측점은 두 장에 함께 표시", h=2.5)
    return pages
