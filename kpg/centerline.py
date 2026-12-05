"""중심선과 횡단선 읽기.

중심선은 CSV(측량표와 같이 X=북, Y=동) 또는 DXF로 준다. DXF는 ZWCAD에서 그린 그대로 읽는다.
- 도면 x가 동(측량 Y), y가 북(측량 X)이고 단위는 m, **실제 좌표**여야 한다. 납품 도면처럼 도곽에 맞춰 옮기거나
  돌린 도면은 점군과 겹치지 않으므로 받지 않는다(현장 좌표계의 사용 범위로 가려낸다).
- centerline.layer의 선(LINE, ARC, LWPOLYLINE, POLYLINE, SPLINE)을 끝점끼리 이어 하나의 선으로 만든다.
  호는 벌어짐 1 mm 이하의 꺾은선으로 바꾼다. 그 레이어의 블록·글자·점은 쓰지 않는다.
- centerline.section_layer를 주면 그 레이어의 직선을 횡단선으로 읽는다(위치, 방향, 좌우 폭을 그린 대로).
"""
from bisect import bisect_right
from collections import Counter
from math import acos, atan, atan2, ceil, cos, degrees, floor, hypot, pi, radians, sin
import re

from .config import InputError, boolean, layer_name, number
from .marks import table

CENTERLINE_COLUMNS = dict(x_north="X", y_east="Y")
TOLERANCE = 0.002          # 측점 거리와 꼭짓점이 같은 위치인지 보는 허용차(m). 좌표는 mm 단위로 적히므로 그보다 조금 크게
JOIN = 0.005               # 선 조각의 끝점끼리 이 거리 안이면 이어진 것으로 본다(m)
SAG = 0.001                # 호를 꺾은선으로 바꿀 때 호와 현 사이의 최대 벌어짐(m)
ARC_STEP_DEG = 0.1         # 호를 나누는 최대 각. 횡단 방향이 참값에서 이 값의 절반(0.05도) 넘게 틀어지지 않게 한다
MIN_CROSSING_DEG = 30.0    # 횡단선과 중심선이 이루는 각이 이보다 작으면 횡단선으로 보지 않는다
CURVES = ("LINE", "ARC", "LWPOLYLINE", "POLYLINE", "SPLINE")
DIRECTED = ("LINE", "LWPOLYLINE", "POLYLINE", "SPLINE")       # 그린 방향이 있는 도형. 호는 항상 반시계로 기록된다
STATION = re.compile(r"\s*NO\.?\s*(\d+)\s*(?:\+\s*(\d+(?:\.\d+)?))?\s*", re.IGNORECASE)


def station_value(value, base, label):
    """측점 거리(m). 숫자 또는 'No.36+13.4' 표기(번호 x station_base_m + 나머지)."""
    if isinstance(value, str):
        found = STATION.fullmatch(value)
        if found:
            rest = float(found.group(2) or 0)
            if rest >= base:
                raise InputError(f"{label}: '+' 뒤의 거리 {rest:g} m가 측점 번호 하나의 길이(station_base_m {base:g} m) 이상입니다")
            return int(found.group(1)) * base + rest
    return float(number(value, label))


class Route:
    """중심선 꺾은선. 꼭짓점은 (E, N)이고 거리는 첫 꼭짓점에서 잰다."""

    def __init__(self, vertices):
        self.vertices = vertices
        self.lengths = [hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(vertices, vertices[1:])]
        self.tangents = [((b[0] - a[0]) / d, (b[1] - a[1]) / d) for (a, b), d in zip(zip(vertices, vertices[1:]), self.lengths)]
        self.chain = [0.0]
        for d in self.lengths:
            self.chain.append(self.chain[-1] + d)
        self.total = self.chain[-1]

    def locate(self, distance, label):
        """첫 꼭짓점에서 distance m 간 지점의 좌표와 진행 방향. 꺾이는 꼭짓점 위에서는 앞뒤 방향의 이등분 방향이다."""
        c = min(max(distance, 0.0), self.total)
        i = min(max(bisect_right(self.chain, c) - 1, 0), len(self.lengths) - 1)
        for k in (i, i + 1):
            if 0 < k < len(self.vertices) - 1 and abs(c - self.chain[k]) < TOLERANCE:
                te, tn = self.tangents[k - 1][0] + self.tangents[k][0], self.tangents[k - 1][1] + self.tangents[k][1]
                norm = hypot(te, tn)
                if norm < 1e-6:
                    raise InputError(f"중심선이 {label}에서 되돌아갑니다")
                return self.vertices[k], (te / norm, tn / norm)
        tangent = self.tangents[i]
        along = c - self.chain[i]
        return (self.vertices[i][0] + along * tangent[0], self.vertices[i][1] + along * tangent[1]), tangent


def inside_area(plane, e, n):
    """좌표가 현장 좌표계를 쓰는 지역(여유 1도) 안인가. 도곽 좌표나 mm 단위 도면을 점군을 읽기 전에 가려낸다."""
    area = plane.crs.area_of_use
    if area is None:
        return True
    try:
        lon, lat = plane.transformer.transform(e, n, direction="INVERSE", errcheck=True)
    except Exception:              # 투영 범위를 벗어난 좌표는 pyproj가 오류를 낸다
        return False
    return area.west - 1 <= lon <= area.east + 1 and area.south - 1 <= lat <= area.north + 1


def check_position(plane, e, n):
    plane.check(e, n)
    if not inside_area(plane, e, n):
        raise InputError(f"좌표 E={e:.3f}, N={n:.3f}가 현장 좌표계 {plane.header}를 쓰는 지역 밖입니다. 실제 좌표인지 확인하세요"
                         "(도곽에 맞춰 옮기거나 돌린 도면, m가 아닌 단위, 다른 좌표계)")


def read_csv(cfg, run, plane):
    vertices = []
    for row, raw in table(cfg, run, "centerline", CENTERLINE_COLUMNS, True):
        try:
            e, n = float(number(raw["y_east"], "y_east")), float(number(raw["x_north"], "x_north"))
            check_position(plane, e, n)
            if vertices and hypot(e - vertices[-1][0], n - vertices[-1][1]) < 0.001:
                raise InputError("앞 꼭짓점과 같은 좌표입니다")
            vertices.append((e, n))
        except InputError as exc:
            run.error("centerline_row", exc, source="centerline", row=row)
    if len(vertices) < 2 and not run.errors:
        raise InputError("중심선에는 꼭짓점이 2개 이상 필요합니다")
    return vertices


def open_dxf(run, path):
    try:
        import ezdxf
        from ezdxf import recover
    except ImportError as exc:
        raise InputError("DXF를 읽으려면 ezdxf가 필요합니다: pip install ezdxf") from exc
    run.track(path)
    try:
        doc = ezdxf.readfile(path)
    except ezdxf.DXFStructureError:
        # 다른 프로그램이 조금 어긋나게 쓴 DXF는 복구해서 읽는다. 복구하고도 남는 문제는 기록한다.
        try:
            doc, auditor = recover.readfile(path)
        except (OSError, ezdxf.DXFError) as exc:
            raise InputError(f"DXF를 읽지 못했습니다: {path.name}: {exc}") from exc
        run.note(f"DXF {path.name}: 구조 오류가 있어 복구해서 읽음 (남은 오류 {len(auditor.errors)}건)")
    except (OSError, ezdxf.DXFError, UnicodeDecodeError) as exc:
        raise InputError(f"DXF를 읽지 못했습니다(DXF가 아니거나 손상됨): {path.name}: {exc}") from exc
    run.note(f"DXF {path.name}: 형식 {doc.dxfversion}, 인코딩 {doc.encoding}, $INSUNITS {doc.header.get('$INSUNITS', '없음')} "
             "(단위 설정과 무관하게 도면 좌표를 m로 읽는다)")
    return doc


def arc_points(center, radius, start, sweep):
    """중심, 반지름, 시작각, 진행각(라디안, 음수면 시계 방향)으로 호 위의 점을 낸다. 양 끝 포함."""
    step = min(2 * acos(1 - SAG / radius) if radius > SAG else pi / 2, radians(ARC_STEP_DEG))
    count = max(1, ceil(abs(sweep) / step - 1e-9))
    return [(center[0] + radius * cos(start + sweep * k / count), center[1] + radius * sin(start + sweep * k / count))
            for k in range(count + 1)]


def bulged(points):
    """[(x, y, bulge)] 꼭짓점 목록을 꺾은선으로. bulge는 그 꼭짓점에서 다음 꼭짓점까지 호의 (중심각/4)의 탄젠트다."""
    result = [points[0][:2]]
    for (x1, y1, bulge), (x2, y2, _) in zip(points, points[1:]):
        chord = hypot(x2 - x1, y2 - y1)
        if abs(bulge) < 1e-12 or chord < 1e-9:
            result.append((x2, y2))
            continue
        sweep = 4 * atan(bulge)
        radius = chord / (2 * abs(sin(sweep / 2)))
        # 현의 중점에서 중심까지: 현에 수직, 반시계 호(bulge > 0)면 진행 방향의 왼쪽
        height = radius * cos(sweep / 2)
        side = 1 if bulge > 0 else -1
        cx = (x1 + x2) / 2 - side * height * (y2 - y1) / chord
        cy = (y1 + y2) / 2 + side * height * (x2 - x1) / chord
        result += arc_points((cx, cy), radius, atan2(y1 - cy, x1 - cx), sweep)[1:-1] + [(x2, y2)]
    return result


def flatten(entity):
    """도형 하나를 실제 좌표의 꺾은선 [(x, y)]으로 바꾼다. 높이(z)는 버린다."""
    kind = entity.dxftype()
    if kind == "LINE":
        return [(entity.dxf.start.x, entity.dxf.start.y), (entity.dxf.end.x, entity.dxf.end.y)]
    if kind == "SPLINE":
        if entity.closed:
            raise InputError("닫힌 스플라인입니다")
        return [(p.x, p.y) for p in entity.flattening(SAG / 10)]        # 방향 오차를 줄이려고 호보다 잘게 나눈다
    if kind == "POLYLINE" and entity.is_3d_polyline:
        if entity.is_closed:
            raise InputError("닫힌 폴리선입니다")
        return [(v.dxf.location.x, v.dxf.location.y) for v in entity.vertices]
    # 여기부터는 도형 좌표계(OCS)에 기록된 2차원 도형이다. 뒤집어 그린 도형(돌출 방향 -Z)도 실제 좌표로 옮긴다.
    ocs = entity.ocs()
    if kind == "ARC":
        c, start = entity.dxf.center, radians(entity.dxf.start_angle)
        sweep = (radians(entity.dxf.end_angle) - start) % (2 * pi) or 2 * pi
        points, z = arc_points((c.x, c.y), entity.dxf.radius, start, sweep), c.z
    elif kind == "LWPOLYLINE":
        if entity.closed:
            raise InputError("닫힌 폴리선입니다")
        points, z = bulged([tuple(p) for p in entity.get_points("xyb")]), entity.dxf.elevation
    elif kind == "POLYLINE" and entity.is_2d_polyline:
        if entity.is_closed:
            raise InputError("닫힌 폴리선입니다")
        points = bulged([(v.dxf.location.x, v.dxf.location.y, v.dxf.get("bulge", 0.0)) for v in entity.vertices])
        z = entity.dxf.elevation.z
    else:
        raise InputError("선으로 읽을 수 없는 도형입니다(면·그물 폴리선)")
    return [(p.x, p.y) for p in (ocs.to_wcs((x, y, z)) for x, y in points)]


def layer_curves(run, doc, layer, label):
    """레이어의 선 도형을 (종류, 핸들, 꺾은선) 목록으로. 레이어 이름은 CAD처럼 대소문자를 가리지 않는다."""
    wanted = layer.casefold()
    found, other, seen = [], Counter(), Counter()
    for entity in doc.modelspace():
        name = entity.dxf.get("layer", "0")
        if entity.dxftype() in CURVES:
            seen[name] += 1
        if name.casefold() != wanted:
            continue
        if entity.dxftype() not in CURVES:
            other[entity.dxftype()] += 1
            continue
        handle = entity.dxf.get("handle", "?")
        try:
            points = flatten(entity)
        except InputError as exc:
            raise InputError(f"{label} '{layer}'의 {entity.dxftype()}(핸들 {handle}): {exc}") from exc
        clean = [points[0]] if points else []
        for p in points[1:]:
            if hypot(p[0] - clean[-1][0], p[1] - clean[-1][1]) >= 0.001:       # CAD 폴리선에는 겹친 꼭짓점이 흔하다
                clean.append(p)
        if len(clean) < 2:
            run.note(f"{label} '{layer}'의 {entity.dxftype()}(핸들 {handle}): 길이가 0이라 쓰지 않음")
            continue
        found.append((entity.dxftype(), handle, clean))
    if other:
        run.note(f"{label} '{layer}'에서 선이 아닌 도형은 쓰지 않음: " + ", ".join(f"{k} {v}개" for k, v in sorted(other.items())))
    if not found:
        layers = ", ".join(f"{name}({count})" for name, count in seen.most_common(15)) or "없음"
        raise InputError(f"{label} '{layer}'에 선(LINE, ARC, 폴리선, 스플라인)이 없습니다. 모형 공간에서 선이 있는 레이어: {layers}. "
                         "블록 안의 선은 읽지 않으니 분해하세요")
    return found


def place(point):
    return f"X(북) {point[1]:.3f}, Y(동) {point[0]:.3f}"


def join(pieces, layer):
    """끝점이 맞닿은 조각들을 하나의 꺾은선으로 잇는다. 방향은 그린 방향이 있는 첫 조각을 따른다.

    (꼭짓점 목록, 그 방향과 반대로 그려진 조각 수)를 돌려준다. 갈라지거나 끊어져 있으면 멈춘다.
    """
    ends = [(i, side, piece[2][-1 if side else 0]) for i, piece in enumerate(pieces) for side in (0, 1)]
    # 끝점마다 JOIN 안에서 가장 가까운 다른 조각의 끝점을 찾는다. 조각이 수천 개여도 되도록 격자로 나눠 찾는다.
    grid = {}
    for index, (_, _, point) in enumerate(ends):
        grid.setdefault((floor(point[0] / JOIN), floor(point[1] / JOIN)), []).append(index)
    nearest = {}
    for i, side, point in ends:
        gx, gy = floor(point[0] / JOIN), floor(point[1] / JOIN)
        near = sorted((hypot(point[0] - ends[k][2][0], point[1] - ends[k][2][1]), ends[k][0], ends[k][1])
                      for dx in (-1, 0, 1) for dy in (-1, 0, 1) for k in grid.get((gx + dx, gy + dy), ()) if ends[k][0] != i)
        near = [item for item in near if item[0] <= JOIN]
        # 같은 자리에 끝점이 둘 더 있으면 갈림길이다. 거리가 뚜렷이 다르면(짧은 토막이 끼어 있는 경우) 가까운 쪽과 잇는다.
        if len(near) > 1 and near[1][0] - near[0][0] < 0.0005:
            raise InputError(f"중심선 레이어 '{layer}'의 선이 {place(point)}에서 세 갈래 이상으로 만납니다. 중심선만 남기세요")
        if near:
            nearest[(i, side)] = near[0][1:]
    partner = {end: other for end, other in nearest.items() if nearest.get(other) == end}       # 서로 가장 가까울 때만 짝
    free = [(i, side) for i, side, _ in ends if (i, side) not in partner]
    chains = []
    unused = set(range(len(pieces)))
    for i, side in free:
        if i not in unused:
            continue
        chain = []
        while True:                               # (i, side)는 이 조각으로 들어가는 끝
            unused.discard(i)
            chain.append((i, side == 0))          # 시작 쪽으로 들어가면 그린 방향 그대로
            follow = partner.get((i, 1 - side))
            if follow is None:
                break
            i, side = follow
        chains.append(chain)
    if unused:
        raise InputError(f"중심선 레이어 '{layer}'에 닫힌 고리가 있습니다. 중심선은 양 끝이 열린 하나의 선이어야 합니다")
    if len(chains) != 1:
        parts = []
        for chain in chains[:6]:
            points = [p for i, forward in chain for p in (pieces[i][2] if forward else pieces[i][2][::-1])]
            length = sum(hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:]))
            parts.append(f"[{place(points[0])} ~ {place(points[-1])}, 길이 {length:.2f} m]")
        raise InputError(f"중심선 레이어 '{layer}'에 서로 이어지지 않은 선이 {len(chains)}개 있습니다: {' '.join(parts)}. "
                         "중심선 하나만 남기거나, 끊어진 곳의 끝점을 맞추세요")
    chain = chains[0]
    directed = [forward for i, forward in chain if pieces[i][0] in DIRECTED]
    if not directed:
        raise InputError(f"중심선 레이어 '{layer}'가 호(ARC)뿐이라 진행 방향을 알 수 없습니다. 폴리선으로 합쳐 주세요")
    first = min((i for i, _ in chain if pieces[i][0] in DIRECTED))        # 파일에 먼저 나온(먼저 그린) 조각
    if not dict(chain)[first]:
        chain = [(i, not forward) for i, forward in reversed(chain)]
    vertices = []
    for i, forward in chain:
        points = pieces[i][2] if forward else pieces[i][2][::-1]
        vertices += points if not vertices else points[1:]
    against = sum(1 for i, forward in chain if pieces[i][0] in DIRECTED and not forward)
    return vertices, against


def read_dxf(cfg, run, plane, doc):
    group = cfg.section("centerline")
    if group.get("layer") is None:
        raise InputError("centerline.layer: DXF에서 중심선이 있는 레이어 이름을 지정하세요")
    layer = layer_name(group["layer"], "centerline.layer")
    pieces = layer_curves(run, doc, layer, "centerline.layer")
    vertices, against = join(pieces, layer)
    if against:
        run.warn("centerline_direction", f"중심선 조각 {len(pieces)}개 중 {against}개가 반대 방향으로 그려져 있습니다. 먼저 그린 조각의 "
                 "방향을 따랐습니다. 아래 시작·끝이 맞는지 확인하고, 반대면 centerline.reverse를 true로 두세요")
    if boolean(group.get("reverse", False), "centerline.reverse"):
        vertices = vertices[::-1]
    for e, n in (vertices[0], vertices[-1], vertices[len(vertices) // 2]):
        check_position(plane, e, n)
    for e, n in vertices:
        plane.check(e, n)
    length = sum(hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(vertices, vertices[1:]))
    run.summary(f"중심선(DXF 레이어 '{layer}', 조각 {len(pieces)}개): 길이 {length:.3f} m, 시작 {place(vertices[0])} -> "
                f"끝 {place(vertices[-1])}. 측점은 시작에서 끝으로 커진다")
    return vertices


def crossing(a, b, c, d):
    """선분 ab와 cd의 교점: (ab 위의 거리 비율, 교점). 만나지 않거나 나란하면 None."""
    rx, ry, sx, sy = b[0] - a[0], b[1] - a[1], d[0] - c[0], d[1] - c[1]
    denominator = rx * sy - ry * sx
    if abs(denominator) < 1e-12:
        return None
    t = ((c[0] - a[0]) * sy - (c[1] - a[1]) * sx) / denominator
    u = ((c[0] - a[0]) * ry - (c[1] - a[1]) * rx) / denominator
    if not (-1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9):
        return None
    return t, (a[0] + t * rx, a[1] + t * ry)


def read_section_lines(cfg, run, doc, route):
    """도면에 그린 횡단선. 선마다 중심선과 만나는 위치(첫 꼭짓점에서의 거리), 횡단 방향, 좌우 폭을 돌려준다.

    횡단 방향은 그린 선의 방향 그대로다(중심선에 직각이 아니어도 된다). 왼쪽·오른쪽은 측점이 커지는 방향을 볼 때다.
    """
    if cfg.section("centerline").get("section_layer") is None:
        return []
    layer = layer_name(cfg.section("centerline")["section_layer"], "centerline.section_layer")
    if layer.casefold() == str(cfg.section("centerline").get("layer")).casefold():
        raise InputError("centerline.section_layer는 중심선 레이어(centerline.layer)와 달라야 합니다")
    lines = []
    for kind, handle, points in layer_curves(run, doc, layer, "centerline.section_layer"):
        where = f"횡단선({kind}, 핸들 {handle}, {place(points[0])} ~ {place(points[-1])})"
        a, b = points[0], points[-1]
        length = hypot(b[0] - a[0], b[1] - a[1])
        if length < 0.1:
            raise InputError(f"{where}: 양 끝이 같은 위치입니다")
        d = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
        bend = max(abs((p[0] - a[0]) * d[1] - (p[1] - a[1]) * d[0]) for p in points)
        if bend > 0.01:
            raise InputError(f"{where}: 직선이 아닙니다(양 끝을 이은 선에서 {bend:.3f} m 벗어남). 횡단선은 직선으로 그리세요")
        hits = []
        for k, (p, q) in enumerate(zip(route.vertices, route.vertices[1:])):
            hit = crossing(p, q, a, b)
            if hit is not None and not any(abs(route.chain[k] + hit[0] * route.lengths[k] - h[0]) < TOLERANCE for h in hits):
                hits.append((route.chain[k] + hit[0] * route.lengths[k], hit[1], route.tangents[k]))
        if not hits:
            raise InputError(f"{where}: 중심선과 만나지 않습니다. 중심선을 가로지르게 그리세요")
        if len(hits) > 1:
            raise InputError(f"{where}: 중심선과 {len(hits)}번 만납니다(첫 꼭짓점에서 {', '.join(f'{h[0]:.2f}' for h in hits)} m)")
        distance, center, along = hits[0]
        right = (along[1], -along[0])                       # 중심선 진행 방향의 오른쪽
        side = d[0] * right[0] + d[1] * right[1]
        angle = degrees(acos(min(abs(d[0] * along[0] + d[1] * along[1]), 1.0)))
        if angle < MIN_CROSSING_DEG:
            raise InputError(f"{where}: 중심선과 이루는 각이 {angle:.1f}도입니다({MIN_CROSSING_DEG:g}도 이상이어야 횡단선으로 봅니다)")
        if side < 0:
            d, a, b = (-d[0], -d[1]), b, a
        left_m, right_m = hypot(a[0] - center[0], a[1] - center[1]), hypot(b[0] - center[0], b[1] - center[1])
        if min(left_m, right_m) < 0.05:
            raise InputError(f"{where}: 중심선의 한쪽에만 그려져 있습니다(왼쪽 {left_m:.2f} m, 오른쪽 {right_m:.2f} m)")
        lines.append(dict(distance=distance, center=center, tangent=(-d[1], d[0]), left=round(left_m, 3), right=round(right_m, 3),
                          skew=round(90.0 - angle, 3), handle=handle))
    run.note(f"도면의 횡단선(레이어 '{layer}') {len(lines)}개")
    return lines


def read_route(cfg, run, plane):
    """(중심선 꼭짓점 [(E, N)], 도면에 그린 횡단선 목록). 오류가 기록되면 호출한 쪽에서 멈춘다."""
    path = cfg.file("centerline", "file")
    suffix = path.suffix.lower()
    if suffix == ".dwg":
        raise InputError("DWG는 읽지 못합니다. ZWCAD의 '다른 이름으로 저장'에서 DXF로 저장한 파일을 지정하세요")
    if suffix != ".dxf":
        for key in ("layer", "section_layer", "reverse"):
            if cfg.section("centerline").get(key) not in (None, False):
                raise InputError(f"centerline.{key}는 중심선 파일이 DXF일 때만 씁니다")
        return read_csv(cfg, run, plane), []
    doc = open_dxf(run, path)
    vertices = read_dxf(cfg, run, plane, doc)
    return vertices, read_section_lines(cfg, run, doc, Route(vertices))
