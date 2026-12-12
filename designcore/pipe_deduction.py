"""되메우기 단면 공제와 실연장 공제를 독립적으로 시산한다. 단위는 m, ㎡, ㎥."""
from collections import defaultdict
from dataclasses import dataclass
from math import atan, ceil, fsum, hypot, isfinite, pi, sin, tau

from shapely import LinearRing, Point, Polygon, union_all
from shapely.errors import GEOSException


_SEGMENTS = 16_384
_KINDS = {"foundation", "sand", "structure", "manhole", "other"}


def _number(value, label):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError(f"{label}에 유한한 숫자가 필요합니다")
    return value


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _rows(value, field):
    if not isinstance(value, list) or any(not isinstance(r, dict) for r in value):
        raise ValueError(f"{field} 목록을 확인하세요")
    return value


def _point(p):
    if not isinstance(p, (list, tuple)) or len(p) not in (2, 3):
        raise ValueError("경계 정점에는 횡거리·표고 및 선택 원호 bulge를 지정하세요")
    return tuple(_number(x, "단면 좌표") for x in p)


def _diameter(row):
    diameter = _number(row.get("outer_diameter_m"), "실외경")
    if diameter <= 0:
        raise ValueError("실외경은 양수여야 합니다")
    if row.get("inner_diameter_m") is not None:
        if not 0 < _number(row["inner_diameter_m"], "내경") < diameter:
            raise ValueError("내경은 양수이고 실외경보다 작아야 합니다")
    return diameter


@dataclass
class _Shape:
    polygon: object
    area: float
    error: float


def _ring(raw):
    if not isinstance(raw, list) or len(raw) < 2:
        raise ValueError("닫힌 경계 고리의 정점이 부족합니다")
    vertices = [_point(p) for p in raw]
    line, corrections, errors = [], [], []
    for i, p in enumerate(vertices):
        x, y = p[:2]
        u, v = vertices[(i+1) % len(vertices)][:2]
        b = p[2] if len(p) == 3 else 0
        line.append((x, y))
        if not b:
            continue
        dx, dy = u-x, v-y
        if not dx and not dy:
            raise ValueError("원호의 시작점과 끝점이 같습니다")
        sweep = 4 * atan(b)
        n = max(2, ceil(abs(sweep) * _SEGMENTS / tau))
        if len(line) + n > 500_000:
            raise ValueError("원호 세분 정점이 너무 많습니다")
        k = (1/b-b)/4
        rx, ry = -dx/2+dy*k, -dy/2-dx*k
        radius = _number(hypot(rx, ry), "원호 반경")
        for j in range(1, n):
            t = sweep*j/n
            c, s = -2*sin(t/2)**2, sin(t)
            line.append((x + (c*rx-s*ry), y + (s*rx+c*ry)))
        # 현으로 바꾼 각 조각의 원호분 면적. 교집합에서의 오차는 절댓값을 합한다.
        corrections.append(radius**2 * (sweep - n*sin(sweep/n)) / 2)
        errors.append(radius**2 * abs(sweep)**3 / (12*n*n))
    if len(line) < 3:
        raise ValueError("닫힌 경계가 퇴화했습니다")
    ring = LinearRing(line)
    if not ring.is_valid or not ring.is_simple:
        raise ValueError("경계가 자체 교차하거나 퇴화했습니다")
    return ring, fsum(corrections) * (1 if ring.is_ccw else -1), fsum(errors)


def _polygon(row):
    exterior, adjustment, error = _ring(row.get("outer"))
    raw = row.get("holes", [])
    if not isinstance(raw, list):
        raise ValueError("내부 구멍은 경계 고리 목록으로 입력하세요")
    holes = []
    for item in raw:
        hole, delta, bound = _ring(item)
        holes.append(hole)
        adjustment -= delta
        error += bound
    polygon = Polygon(exterior, holes)
    if not polygon.is_valid or not polygon.area or not polygon.area + adjustment > 0:
        raise ValueError("경계와 내부 구멍의 위치를 확인하세요")
    return _Shape(polygon, _number(polygon.area + adjustment, "경계 넓이"), error)


def _shape(row):
    if row.get("kind") == "pipe":
        r = _diameter(row) / 2
        x, y = _point(row.get("center"))
        poly = Point(x, y).buffer(r, quad_segs=_SEGMENTS//4)
        if not poly.is_valid or poly.is_empty or not poly.area:
            raise ValueError("도면 좌표에서 관의 외경을 구분할 수 없습니다")
        return _Shape(poly, _number(pi*r*r, "관 외경 면적"), r*r*tau**3 / (12*_SEGMENTS**2))
    if row.get("kind") not in _KINDS:
        raise ValueError("관·구조물·기초·모래 등의 종류를 확인하세요")
    return _polygon(row)


def _union(shapes):
    if not shapes:
        return _Shape(Polygon(), 0., 0.)
    if len(shapes) == 1:
        return shapes[0]
    union = union_all([s.polygon for s in shapes])
    return _Shape(union, union.area, fsum(s.error for s in shapes))


def _section(row, need_objects):
    gross = _union([_polygon(r) for r in _rows(row.get("boundary"), "되메우기 경계")])
    seen, shapes, details = set(), [], []
    by_kind, full = defaultdict(float), defaultdict(float)
    for obj in _rows(row.get("objects", None if need_objects else []), "공제 대상"):
        identity = obj.get("id")
        if not _text(identity) or identity.strip() in seen:
            raise ValueError("단면 공제 대상의 번호가 없거나 중복됩니다")
        seen.add(identity.strip())
        shape = _shape(obj)
        # 온전히 담긴 경우는 원의 실제 면적, 일부만 들어간 경우는 교집합을 쓴다.
        inside = (shape.area if gross.polygon.covers(shape.polygon) else
                  gross.polygon.intersection(shape.polygon).area)
        details.append(dict(obj, area_m2=shape.area, inside_m2=inside))
        shapes.append(shape)
        by_kind[obj["kind"]] += inside
        full[obj["kind"]] += shape.area
    total = fsum(o["inside_m2"] for o in details)
    covered = _union(shapes)
    # 경계끼리 닿아도 내부가 겹치지 않으면 관별 원 면적을 그대로 쓴다.
    if all(a.polygon.relate_pattern(b.polygon, "F********")
           for i, a in enumerate(shapes) for b in shapes[:i]):
        removed = total
    else:
        removed = gross.polygon.intersection(covered.polygon).area
    # 파편화된 호와 뒤이은 합집합에서 생기는 현 근사 차이를 보수적으로 합산한다.
    error = 2 * (gross.error + covered.error)
    if removed > gross.area + error:
        raise ValueError("단면 공제 후 면적이 음수입니다")
    removed = min(gross.area, total, removed)
    return dict(gross_m2=gross.area, deduction_m2=removed, net_m2=gross.area-removed,
                objects=details, by_kind_m2=dict(by_kind), by_kind_area_m2=dict(full),
                overlap_m2=total-removed,
                error_bound_m2=error)


def _sections(data, result):
    rows = _rows(data.get("sections"), "단면")
    if len(rows) < 2 or "gross_m3" in data:
        raise ValueError("단면을 두 개 이상 지정하고 별도 총량과 중복 입력하지 마세요")
    use_objects = any("objects" in r for r in rows)
    previous = None
    for row in rows:
        station = _number(row.get("station_m"), "측점")
        face = row.get("face", "single")
        if station < 0 or face not in ("single", "before", "after"):
            raise ValueError("단면의 측점과 직전·직후 구분을 확인하세요")
        if not _text(row.get("source")):
            result["issues"].append(f"{station} m 단면의 출처 미확인")
        at = _section(row, use_objects)
        at.update(station_m=station, face=face, source=row.get("source"), distance_m=None)
        if previous is not None:
            dist = station - previous["station_m"]
            if (dist < 0 or (dist == 0) != (previous["face"] == "before")
                    or (dist == 0) != (face == "after")):
                raise ValueError("같은 측점의 직전·직후와 오름차순을 확인하세요")
            at["distance_m"] = dist
        elif face == "after":
            raise ValueError("직후 단면에 대응하는 직전 단면이 없습니다")
        for key in ("gross", "deduction", "net", "error_bound"):
            at[key+"_m3"] = None
            if previous is not None:
                volume = (previous[key+"_m2"] + at[key+"_m2"]) * at["distance_m"] / 2
                at[key+"_m3"] = _number(volume, "구간 체적")
        result["sections"].append(at)
        previous = at
    if previous["face"] == "before":
        raise ValueError("직전 단면에 대응하는 직후 단면이 없습니다")
    volumes = result["sections"][1:]
    result["gross_m3"] = fsum(r["gross_m3"] for r in volumes)
    result["error_bound_m3"] = fsum(r["error_bound_m3"] for r in volumes)
    if use_objects:
        result["section_deduction_m3"] = fsum(r["deduction_m3"] for r in volumes)
    else:
        for row in result["sections"]:
            for key in ("deduction_m2", "deduction_m3", "net_m2", "net_m3", "overlap_m2"):
                row[key] = None


def _length(data, result):
    seen = set()
    for group in ("pipes", "extras"):
        for row in _rows(data.get(group, []), group):
            key = row.get("id")
            if not _text(key) or key.strip() in seen:
                raise ValueError("실연장 또는 별도 공제 대상의 번호가 없거나 중복됩니다")
            seen.add(key.strip())
            if not _text(row.get("source")):
                result["issues"].append(f"{key} 공제 근거 미확인")
            if group == "pipes":
                length = _number(row.get("actual_length_m"), "관 실연장")
                excluded = _number(row.get("excluded_length_m"), "관 제외 연장")
                if not 0 <= excluded <= length or length <= 0:
                    raise ValueError("관 실연장과 제외 연장을 확인하세요")
                volume = pi * (_diameter(row)/2)**2 * (length-excluded)
                result[group].append(dict(row, effective_length_m=length-excluded,
                                          deduction_m3=_number(volume, "관 체적")))
            else:
                volume = _number(row.get("volume_m3"), "별도 공제량")
                if volume < 0 or row.get("kind") not in _KINDS:
                    raise ValueError("별도 공제 종류와 수량을 확인하세요")
                result[group].append(dict(row, deduction_m3=volume))
    if seen:
        result["length_deduction_m3"] = fsum(r["deduction_m3"] for r in result["pipes"]+result["extras"])


def calculate(data: dict) -> dict:
    """단면 방식과 실연장 방식은 대안이다. 선택과 근거가 확인될 때만 한 방식의 합계를 낸다."""
    if not isinstance(data, dict):
        raise ValueError("공제 조건은 객체로 지정하세요")
    method = data.get("method")
    issues = []
    result = dict(method=method, gross_m3=None, deduction_m3=None, net_m3=None, ledger_m3=None,
                  diff_m3=None, issues=issues, warnings=[], sections=[], pipes=[], extras=[],
                  error_bound_m3=None)
    for kind in ("section", "length"):
        for field in ("deduction", "net", "diff"):
            result[f"{kind}_{field}_m3"] = None
    try:
        if "sections" in data:
            _sections(data, result)
        else:
            gross = _number(data.get("gross_m3"), "공제 전 체적")
            if gross < 0:
                raise ValueError("공제 전 체적이 음수입니다")
            result["gross_m3"] = gross
        if data.get("ledger_m3") is not None:
            result["ledger_m3"] = _number(data["ledger_m3"], "원표 기입량")
            if result["ledger_m3"] < 0:
                raise ValueError("원표 기입량이 음수입니다")
        _length(data, result)
        for kind in ("section", "length"):
            amount = result[kind+"_deduction_m3"]
            if amount is None:
                continue
            net = result["gross_m3"] - amount
            if net < 0:
                issues.append(f"{kind} 공제 후 수량이 음수입니다")
                continue
            result[kind+"_net_m3"] = net
            if result["ledger_m3"] is not None:
                result[kind+"_diff_m3"] = net - result["ledger_m3"]
    except (ValueError, TypeError, ArithmeticError, GEOSException) as exc:
        issues.append(str(exc))
    if method not in ("section", "length"):
        issues.append("단면과 실연장 중 한 가지 공제 방식만 선택하세요")
    elif result[method+"_net_m3"] is None:
        issues.append("선택한 공제 방식의 단면 또는 관별 근거가 불완전합니다")
    if not _text(data.get("evidence")):
        issues.append("공제 방식과 적용 범위의 확인 근거가 필요합니다")
    if not issues:
        for field in ("deduction", "net", "diff"):
            result[field+"_m3"] = result[method+"_"+field+"_m3"]
    return result
