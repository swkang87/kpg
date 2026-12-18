"""계획평면도의 IP, 원곡선·완화곡선 제원과 CAD에서 한 번에 옮길 수 있는 제원표."""
from cmath import phase, rect
from math import degrees, hypot, isfinite, radians

from ezdxf.enums import TextEntityAlignment as Align
from shapely import LineString, Polygon, STRtree

from designcore.alignment import TransitionCurve


def station_text(sta):
    km, m = divmod(round(abs(sta)*10000), 10000000)
    return ("-" if sta < 0 else "") + f"{km}+{m/10000:.4f}"


def _xy(z):
    return z.real, z.imag


def _at(line, station):
    pos = line.at(station)
    return complex(pos.e_m, pos.n_m), complex(pos.tangent_e, pos.tangent_n)


def _rotation(t):
    return round(degrees(phase(t)), 10) % 360


def _angle(value):
    # 초의 반올림이 60을 넘으면 분과 도로 올린다.
    minutes, hundredths = divmod(round(value*360000), 6000)
    degrees_, minutes = divmod(minutes, 60)
    return f"{degrees_}-{minutes}-{hundredths/100:.2f}"


def _box(p, index, origin, tangent, offset, rows, occupied, obstacles=None):
    # 표의 위쪽 가운데가 기준이다. 짧은 노선은 먼저 놓은 표와 겹치면 밖으로 옮긴다.
    height = 5*len(rows)
    for _ in range(3*len(occupied)+10 if obstacles is not None else len(occupied)+1):
        anchor = origin + tangent*complex(-22.5, offset)
        # 기울어진 제원표 바깥의 빈 삼각형에 있는 도각 문자는 그대로 둔다.
        outline = Polygon([_xy(anchor+tangent*complex(x, y)) for x, y in
                           ((0, 0), (45, 0), (45, -height), (0, -height))])
        if (all(outline.distance(other) >= 1 for other in occupied)
                and (obstacles is None or not obstacles.query(outline, predicate="intersects").size)):
            break
        offset += height+2 if offset > 0 else -height-2
    else:
        p.issues.append(f"IP 표 {index} 간격 부족 · 제원표의 위치를 확인하세요.")
    occupied.append(outline)
    name = f"KPG-IP정보-{index}"
    block = p.doc.blocks.new(name)
    for i in range(len(rows)+1):
        block.add_line((0, -5*i), (45, -5*i), dxfattribs={"layer": "곡선정보심볼"})
    for x in (0, 10, 45):
        block.add_line((x, 0), (x, -height), dxfattribs={"layer": "곡선정보심볼"})
    for i, (label, value) in enumerate(rows):
        for x, text, width in ((5, label, 9), (27.5, value, 33)):
            attrs = dict(layer="일반문자", style="KPG", width=min(1., width/(len(text)*2.1)))
            block.add_text(text, height=2.5, dxfattribs=attrs).set_placement(
                (x, -3.75-5*i), align=Align.CENTER)
    p.space.add_blockref(name, _xy(anchor), dxfattribs=dict(layer="곡선정보심볼", rotation=_rotation(tangent)))
    p.annotations[p.space[-1]] = f"box:{index}"


def _footprint(e, shift=0j):
    d = e.dxf
    anchor = e.get_placement()[1]
    t = rect(1, radians(d.rotation))
    width = .82*d.height*d.width*len(d.text)
    start = complex(anchor.x, anchor.y)+shift-t*width*d.halign/2
    return Polygon([_xy(start+t*complex(x, y)) for x, y in
                    ((-.4, -.4), (width+.4, -.4), (width+.4, d.height+.4), (-.4, d.height+.4))])


def _space_notes(p):
    """긴 제원표와 짧은 연속 곡선에서 문자를 밀어낸다. 인출선 시작점은 고정한다."""
    from collections import defaultdict
    from shapely import affinity

    buckets = defaultdict(list)

    def cells(poly):
        x, y, xx, yy = (int(v//50) for v in poly.bounds)
        return ((i, j) for i in range(x, xx+1) for j in range(y, yy+1))

    def clear(poly):
        return all(not poly.intersects(other) for cell in cells(poly) for other in buckets[cell])

    def reserve(poly):
        for cell in cells(poly):
            buckets[cell].append(poly)

    groups = defaultdict(list)
    for e in p.space.query('TEXT[layer=="측점문자"]'):
        reserve(_footprint(e))
    for e, key in p.annotations.items():
        if key.startswith(("label:", "leader:", "radius:")):
            groups[key].append(e)
    for key, group in groups.items():
        texts = [e for e in group if e.dxftype() == "TEXT"]
        tangent = rect(1, radians(texts[0].dxf.rotation))
        boxes = [_footprint(e) for e in texts]
        # 2개 문자는 한 묶음으로 옮긴다. 인출선 문자는 원래 방향을 유지한다.
        if key.startswith("leader:"):
            offsets = list(range(0, 100, 5))
        else:
            offsets = [0] + [5*n*d for n in range(1, 20) for d in (1j, -1j, 1, -1)]
        for off in offsets:
            delta = tangent*off
            shapes = [affinity.translate(box, delta.real, delta.imag) for box in boxes]
            if all(map(clear, shapes)):
                if off:
                    for e in texts:
                        e.translate(delta.real, delta.imag, 0)
                    if group[0].dxftype() == "LINE":
                        group[0].dxf.end += (delta.real, delta.imag, 0)
                break
        else:
            shapes = boxes
            p.issues.append(f"{texts[0].dxf.text} 문자 간격 부족 · 캐드 메뉴에서 주석을 옮기세요.")
        for shape in shapes:
            reserve(shape)


def _fit_grid(p, occupied, step):
    """좌표값과 도각선은 유지하고 제원에 걸린 글자만 같은 도각선을 따라 옮긴다."""
    fixed = list(occupied)
    fixed.extend(_footprint(e) for e in p.space.query("TEXT")
                 if e.dxf.layer in ("IP문자", "곡선제원문자", "측점문자"))
    tree = STRtree(fixed)
    for e in p.space.query('TEXT[layer=="도각좌표문자"]'):
        direction = 1j if e.dxf.rotation == 270 else -1
        for i in (range(6) if p.layout < 14 else (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, -2, -3, -4, -5)):
            shift = direction*i*min(8., step/10)
            if not tree.query(_footprint(e, shift), predicate="intersects").size:
                if i:
                    e.translate(shift.real, shift.imag, 0)
                break
        else:
            p.issues.append(f"도각 좌표 {e.dxf.text} 간격 부족 · 좌표 표기 간격을 확인하세요.")


def _leader(p, point, direction, station, label, stations, radius):
    # 측점 문자와 만나는 구간을 인출선 방향으로 투영한다. 좁은 쪽은 선과의 여백을 줄인다.
    angle = _rotation(direction)
    sta = "STA " + station_text(station)
    extent = 1.6*len(sta)
    spans = []
    for center, half in stations:
        delta = (center-point)*direction.conjugate()
        across = abs(direction.imag)*half + abs(direction.real)*1.15
        if abs(delta.imag) >= across+3.2:
            continue
        along = abs(direction.real)*half + abs(direction.imag)*1.15
        spans.append((delta.real-along, delta.real+along, abs(delta.imag)-across))
    # 두 인출선이 원의 중심에서 교차한다. 작은 반경이면 교차점을 지나서 문자를 쓴다.
    start = radius+3.5 if radius < extent+4.5 else 1.
    gap = 1.
    for a, b, clearance in sorted(spans):
        if b < start-.3 or a > start+extent+.3 or clearance >= 3.2:
            continue
        if clearance >= 2.65:
            gap = .45
        else:
            start = b+.4
    key = f"leader:{label}:{station}"
    p.line("곡선제원인출선", _xy(point), _xy(point+direction*max(24.4, start+extent+1)))
    p.annotations[p.space[-1]] = key
    for value, off in ((label, gap), (sta, -2-gap)):
        p.text("곡선제원문자", _xy(point+direction*complex(start, off)), value, 2, angle,
               align=Align.LEFT)
        p.annotations[p.space[-1]] = key


def draw_ips(p, line, start, end, boxes, grid_step=0):
    """출력 범위 안의 실제 접점만 사용하고, 부분 출력 끝을 BP·EP로 바꾸지 않는다."""
    for layer, color in (("IP라인", 1), ("곡선제원인출선", 1), ("곡선제원문자", 3),
                         ("곡선정보심볼", 3), ("일반문자", 3)):
        p.doc.layers.add(layer, color=color, linetype="CONTIN")
    symbol = p.doc.blocks.new("KPG-IP")
    for r in (.7, 1.):
        symbol.add_circle((0, 0), r, dxfattribs={"layer": "IP심볼"})
    occupied = []
    tables = []
    stations = []
    for text in p.space.query('TEXT[layer=="측점문자"]'):
        q = text.get_placement()[1]
        stations.append((complex(q.x, q.y+1), .75*len(text.dxf.text)*text.dxf.width))

    def mark(index, name, point, t, curve=None):
        p.space.add_blockref(symbol.name, _xy(point), dxfattribs={"layer": "IP심볼"})
        rows = [("I P", str(index) if curve else name), ("X", f"{point.imag:.5f}"), ("Y", f"{point.real:.5f}")]
        if curve:
            sign = 1 if curve.direction == "left" else -1
            label = point - 9.5j*sign*t
            align = Align.CENTER
            offset = -16 if sign == 1 else 16 + 40
            r, tl = curve.radius_m, curve.tangent_length_m
            # SL = hypot(R, TL) - R. 작은 교각에서 큰 두 수의 뺄셈을 피한다.
            sl = tl*(tl/(hypot(r, tl)+r))
            rows.extend([("I A", _angle(curve.angle_deg)), ("R", f"{r:.5f}")])
            if isinstance(curve, TransitionCurve):
                sl = abs(point-_at(line, (curve.bc_m+curve.ec_m)/2)[0])
                rows.extend([("A", f"{curve.spiral_a_m:.5f}"), ("L", f"{curve.bc_m-curve.ts_m:.5f}"),
                             ("TCL", f"{curve.st_m-curve.ts_m:.5f}")])
                if sign < 0:
                    offset += 15
            rows.extend([("T L", f"{tl:.5f}"), ("C L", f"{curve.arc_length_m:.5f}"), ("S L", f"{sl:.5f}")])
        else:
            label = point + (-6 if name == "BP" else 6)*t
            align = Align.RIGHT if name == "BP" else Align.LEFT
            offset = -16
        p.text("IP문자", _xy(label), name, 3.5, _rotation(t), align=align)
        p.annotations[p.space[-1]] = f"label:{name}"
        if boxes:
            if p.layout >= 14:
                tables.append((index, point, t, offset, rows))
            else:
                _box(p, index, point, t, offset, rows, occupied)

    previous, t = _at(line, start)
    if start == line.start_sta_m:
        mark(0, "BP", previous, t)
    corners = getattr(line, "corner_stations", ())
    connected = False
    for curve in line.curves:
        transition = isinstance(curve, TransitionCurve)
        extended = transition and p.layout >= 14
        a, b = (curve.ts_m, curve.st_m) if extended else (curve.bc_m, curve.ec_m)
        if b <= start or a >= end:
            continue
        i = curve.ip_index
        tl = curve.tangent_length_m
        inward = 1j if curve.direction == "left" else -1j
        contacts = [(a, "BC", inward), (b, "EC", inward)]
        if extended:
            contacts = [(a, "TS", -inward), (curve.bc_m, "SC", inward),
                        (curve.ec_m, "CS", inward), (b, "ST", -inward)]
        if p.layout >= 14 and not start <= a < b <= end:
            for s, label, side in contacts:
                if start <= s <= end and s not in corners:
                    point, tangent = _at(line, s)
                    _leader(p, point, side*tangent, s, label, stations, curve.radius_m)
            p.issues.append(f"IP{i} 부분 출력 · 구간 내 접점만 표시하고 교점과 표는 생략했습니다.")
            previous, connected = None, False
            continue
        if ((transition and not extended) or tl is None or not isfinite(tl)
                or a in corners or b in corners or not start <= a < b <= end):
            p.issues.append(f"IP{i} 원곡선 제원 보류 · 완화곡선, 접선 또는 출력 범위를 확인하세요.")
            previous = None
            connected = False
            continue
        bc, t0 = _at(line, a)
        ec, t1 = _at(line, b)
        ip = bc + t0*tl
        if abs(ip-(ec-t1*tl)) > 1e-6 or abs(t0+t1) < 1e-9:
            raise ValueError(f"IP{i}의 접선 교점을 확인하세요.")
        bisector = (t0+t1)/abs(t0+t1)
        if previous is not None and not corners:
            p.line("IP라인", _xy(previous), _xy(ip))
        previous = ip
        connected = True
        mark(i, f"IP{i}", ip, bisector, curve)
        for s, label, side in contacts:
            point, tangent = _at(line, s)
            _leader(p, point, side*tangent, s, label, stations, curve.radius_m)
        mid, _ = _at(line, (curve.bc_m+curve.ec_m)/2)
        normal = inward*bisector
        radius = str(float(curve.radius_m))
        p.text("IP문자", _xy(mid+20*normal), "R = "+radius, 3.5, _rotation(normal), align=Align.LEFT)
        p.annotations[p.space[-1]] = f"radius:{i}"
    last, t = _at(line, end)
    if connected and not corners:
        p.line("IP라인", _xy(previous), _xy(last))
    if end == line.end_sta_m:
        mark(max((c.ip_index for c in line.curves), default=0)+1, "EP", last, t)
    if p.layout >= 14:
        _space_notes(p)
        # 180차 서식은 표를 먼저 놓았다. 새 서식은 인출선이 표를 관통하지 않게 나중에 놓는다.
        obstacles = [_footprint(e) for e in p.space.query("TEXT") if e.dxf.layer != "도각좌표문자"]
        obstacles.extend(LineString([tuple(e.dxf.start)[:2], tuple(e.dxf.end)[:2]]).buffer(.5)
                         for e in p.space.query("LINE") if e.dxf.layer in ("곡선제원인출선", "IP라인"))
        obstacles.extend(LineString(e.get_points("xy")) for e in p.space.query("LWPOLYLINE"))
        fixed = STRtree(obstacles)
        for table in tables:
            _box(p, *table, occupied, fixed)
    if grid_step and line.curves:
        _fit_grid(p, occupied, grid_step)
