"""계획 포장·사면의 연속 구간과 사용자가 지정한 현황 객체를 XY에서 대조한다."""
from dataclasses import dataclass

from shapely import LineString, Polygon, STRtree, box
from shapely.ops import nearest_points

from .plan_base import FLATNESS, ROLES
from .plan_layout import layout


@dataclass
class Review:
    layout: object
    conflicts: list
    issues: list


def _objects(base, roles, issues):
    objects, shapes = [], []
    for f in base.features:
        role = roles.get(f.layer)
        if not role or f.kind in ("TEXT", "MTEXT"):
            continue
        shape = f.shape
        if role == "building":
            if f.closed and len(shape.coords) >= 4 and shape.is_ring:
                shape = Polygon(shape)
            else:
                issues.append(f"{f.layer} #{f.handle} 건물 외곽이 닫힌 단순 경계가 아닙니다. 내부 검사 보류")
        objects.append(f)
        shapes.append(shape)
    for key in sorted(set(roles)-{f.layer for f in objects}):
        issues.append(f"{key} 검사 가능한 도형이 없습니다")
    return objects, shapes


def _ribbons(data, issues):
    """폐합한 건물은 내부도 검사한다. 지적경계·담장은 선 자체만 검사한다."""
    for i, seg in enumerate(data.plan["segments"]):
        if not seg["axis"]:
            continue
        a, b = data.rows[i:i+2]
        if not seg["left_edge"] or not seg["right_edge"]:
            issues.append(f'{a["sheet_label"]}~{b["sheet_label"]} 포장 경계 누락으로 간섭 검사 보류')
            continue
        for name, left, right in (("포장", "left_edge", "right_edge"),
                                  ("좌측 사면", "left_toe", "left_edge"),
                                  ("우측 사면", "right_edge", "right_toe")):
            outer, inner = seg[left], seg[right]
            if not outer or not inner or outer == inner:
                continue
            poly = Polygon([*outer, *reversed(inner)])
            if not poly.is_valid or poly.area == 0:
                issues.append(f'{a["sheet_label"]}~{b["sheet_label"]} {name} 경계가 겹칩니다. 간섭 검사 보류')
                continue
            yield i, name, poly


def review(base, spec, root, terrain_cache=None):
    data = layout(base, spec, root, terrain_cache)
    return inspect_layout(base, spec["roles"], data)


def inspect_layout(base, roles, data):
    issues = base.warnings(roles) + data.plan["issues"]
    for row in data.rows:
        span = row.get("terrain_span")
        if span and span["blocked"]:
            issues.append(f'{span["start_m"]:g}~{span["end_m"]:g} m 지형 보류 · {span["reason"]}')
    if not base.doc.units:
        issues.append("현황도 삽입 단위 미지정. 사용자가 확인한 모형 1단위 = 1 m 적용")
    objects, shapes = _objects(base, roles, issues)
    tree = STRtree(shapes)
    hits = {}
    # 분할한 두 도형이 접하면 현 근사 오차만큼 떨어질 수 있다. 법정 이격거리와 별도다.
    near = 3*FLATNESS
    axis = LineString([p for seg in data.plan["segments"] for p in seg["axis"]])
    if not axis.is_simple:
        raise ValueError("계획 중심선에 자기 교차가 있습니다. 한 노선씩 분리하세요")
    extent = box(*base.bounds).convex_hull
    if not extent.intersects(axis):
        raise ValueError("현황도 범위 밖에 중심선이 있습니다. 동·북 좌표, 기준계와 단위를 확인하세요")
    if not extent.covers(axis):
        issues.append("중심선 일부가 현황도 범위를 벗어납니다. 범위 밖은 간섭 미검토")
    for i, zone, area in _ribbons(data, issues):
        a, b = data.rows[i:i+2]
        for j in sorted(tree.query(area.buffer(near).envelope)):
            obj = objects[j]
            shape = shapes[j]
            if area.intersects(shape):
                point = area.intersection(shape).representative_point()
                status = "교차·접촉"
            elif area.distance(shape) <= near:
                point = nearest_points(area, shape)[0]
                status = "근접 확인"
            else:
                continue
            # 같은 객체가 여러 구간에 걸치면 구간과 영역별로 구분한다.
            hits[i, obj.handle, zone] = dict(layer=obj.layer, handle=obj.handle, role=ROLES[roles[obj.layer]],
                                              zone=zone, status=status, start_m=a["station_m"],
                                              end_m=b["station_m"], e_m=point.x, n_m=point.y)
            if len(hits) > 20000:
                raise ValueError("간섭 후보가 2만 건을 넘습니다. 레이어 또는 구간을 나누세요")
    return Review(data, list(hits.values()), list(dict.fromkeys(issues)))
