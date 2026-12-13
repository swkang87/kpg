"""실좌표 평면 검토. 구간 이음선이 담장 경계로 집계되지 않도록 먼저 합친다."""

from math import fsum

from shapely import Polygon, set_precision, union_all

GRID_M = 1e-7  # 공선 판별용 수치 격자. 원도와 계산용 횡단은 수정하지 않는다.


def footprint(plan, slopes=False):
    polygons = []
    for seg in plan["segments"]:
        if not seg["axis"]:
            continue
        left, right = seg["left_edge"], seg["right_edge"]
        if not left or not right:
            raise ValueError("포장 경계가 빠져 저촉량을 계산할 수 없습니다")
        if slopes:
            left, right = seg["left_toe"] or left, seg["right_toe"] or right
        area = Polygon([*left, *reversed(right)])
        if not area.is_valid or area.area <= 0:
            raise ValueError("계획 영역 자기 교차 또는 폭 역전")
        polygons.append(area)
    zone = union_all(polygons)
    if zone.is_empty or fsum(p.area for p in polygons) - zone.area > 1e-6:
        raise ValueError("계획 구간끼리 중복되거나 면적이 없습니다")
    return zone


def _contact(zone, line):
    # 폐집합 교차 길이에서 경계 공선만 뺀다. 가로지르는 선의 양 끝을 잘라내지 않는다.
    snapped = set_precision(zone, GRID_M)
    shape = set_precision(line, GRID_M)
    if shape.is_empty or snapped.is_empty:
        raise ValueError("경계 판별 정밀도보다 작은 도형")
    shared = snapped.boundary.intersection(shape)
    inside = snapped.intersection(shape).difference(shared)
    return inside.length, shared.length, not shared.is_empty


def overlaps(zone, existing, objects, holes, curved=False):
    """객체별 내역과 역할별 합집합을 구한다. 구멍은 지정한 필지에만 적용한다."""
    groups = {}
    details, notes = [], []
    extra = zone.difference(existing)
    for role, key, shape, closed in objects:
        if role in ("parcel", "building"):
            if not closed or shape.geom_type != "LineString" or not shape.is_ring:
                raise ValueError(f"#{key} 폐합되지 않거나 자기 교차하는 면")
            shape = Polygon(shape.coords, [h.coords for h in holes.get(key, [])])
            if not shape.is_valid or not shape.area:
                raise ValueError(f"#{key} 제외부 또는 외곽선 오류")
        groups.setdefault(role, []).append(shape)
        part = zone.intersection(shape)
        item = dict(handle=key, role=role)
        if role == "wall" and shape.geom_type == "LineString":
            inside, edge, contact = _contact(zone, shape)
            item.update(inside_m=inside, edge_m=edge, touch=contact)
        elif role in ("building", "parcel"):
            item.update(
                area_m2=part.area,
                added_m2=extra.intersection(shape).area,
                touch=not part.is_empty and not part.area,
            )
        else:
            item.update(touch=not part.is_empty)
        if curved and zone.boundary.distance(shape) <= 0.002:
            notes.append(f"#{key} 분할 근사 경계 검토 필요")
        details.append(item)
    metrics = {}
    for role, shapes in groups.items():
        total = union_all(shapes)
        if role == "wall":
            lines = [s for s in shapes if s.geom_type == "LineString"]
            if lines:
                length, edge, _ = _contact(zone, union_all(lines))
                metrics.update(wall_m=length, contact_m=edge)
        else:
            metrics[role + "_m2"] = zone.intersection(total).area
            metrics[role + "_added_m2"] = extra.intersection(total).area
    return metrics, details, notes
