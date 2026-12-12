"""확인한 도로 규칙의 한정된 조건과 명시된 사면 끝점만 검사한다."""
from decimal import Decimal

from .geometry import number
from .project import resource


_LABEL = {"radius": "평면곡선 반지름", "vertical": "종단곡선 길이"}


def _record(item, status, message):
    return {"item": item, "status": status, "message": message}


def _curve(spec, standard, rules, mode, *, grade_delta=None):
    kind = spec["kind"]
    table = rules[kind]
    item = f"{spec['alignment_id']} / {spec['station_id']}  {_LABEL[kind]}"
    if not standard or mode != "road":
        return _record(item, "미검토", "도로 대상과 적용 기준을 지정하세요")
    if (not standard.get("applicability_confirmed") or
            not all(standard.get(key) for key in ("reviewer", "scope")) or
            any(standard.get(key) != rules[key] for key in ("title", "edition", "source")) or
            standard.get("clause") != table["clause"]):
        return _record(item, "미검토", "검토자, 적용 확인, 범위 또는 지원하는 판본과 조항을 확인하세요")
    if standard.get("exception_reason"):
        return _record(item, "예외 검토", "기록된 예외 사유를 검토자가 확인해야 합니다")
    if spec.get("design_speed_kmh") != rules["design_speed_kmh"]:
        return _record(item, "미검토", "설계속도 60 km/h 조건에서만 비교합니다")
    if kind == "radius":
        if spec.get("max_superelevation_pct") != table["max_superelevation_pct"] or "radius_m" not in spec:
            return _record(item, "미검토", "적용 최대 편경사 6%와 반지름 입력이 필요합니다")
        value = spec["radius_m"]
        minimum = table["min_radius_m"]
    else:
        if not all(key in spec for key in ("grade_in_pct", "grade_out_pct", "vcl_m")):
            return _record(item, "미검토", "두 종단경사(%)와 종단곡선장(m)을 입력하세요")
        # 실제 VPI의 경사 차는 분수로 대조한다. 출력용 두 실수의 차가 하한을 넘지 않게 한다.
        delta = (grade_delta if grade_delta is not None else
                 Decimal(str(spec["grade_out_pct"])) - Decimal(str(spec["grade_in_pct"])))
        if not delta:
            return _record(item, "미검토", "종단경사 변화가 없습니다")
        k = table["crest_k_m_per_pct" if delta < 0 else "sag_k_m_per_pct"]
        value = spec["vcl_m"]
        minimum = max(table["min_vcl_m"], k * abs(delta))
    display = float(minimum) if grade_delta is not None else minimum
    return _record(item, "하한 미달" if Decimal(str(value)) < minimum else "하한 충족",
                   f"{standard['standard_id']} {table['clause']} 입력 {value} m / 최소 {display} m")


def _end(section, side):
    """이미 주어진 사면 끝점이 지반선 위에 있는지만 대조한다. 임의 연장하지 않는다."""
    label = "좌측" if side == "left" else "우측"
    item = f"{section.alignment_id} / {section.station_id} / {section.face}  {label} 사면"
    if not section.design or not section.ground:
        return _record(item, "미검토", "대응하는 지반선과 토공선이 필요합니다")
    endpoint = section.design[0 if side == "left" else -1]
    x, y = number(endpoint.offset_m, "횡거리"), number(endpoint.elevation_m, "표고")
    for p, q in zip(section.ground, section.ground[1:]):
        if p.offset_m <= endpoint.offset_m <= q.offset_m:
            a, b = number(p.offset_m, "횡거리"), number(q.offset_m, "횡거리")
            z, w = number(p.elevation_m, "표고"), number(q.elevation_m, "표고")
            if a == b:
                touches = min(z, w) <= y <= max(z, w)
            else:
                touches = (y-z)*(b-a) == (x-a)*(w-z)
            if touches:
                return _record(item, "끝점 교차", "입력 사면 끝점과 지반선이 만납니다")
    return _record(item, "미교차", "끝점이 지반선에 닿지 않습니다. 범위와 토공선을 확인하세요")


def evaluate(project, sections):
    """표시용 경고를 만든다. 설계값이나 과업별 허용오차는 자동 수정하지 않는다."""
    standards = {s["standard_id"]: s for s in project["standards"]}
    by_key = {(s.alignment_id, s.station_id, s.face): s for s in sections}
    stations = {key[:2] for key in by_key}
    rules = resource("resources/rules.json")
    checks = []
    seen = set()
    for spec in project.get("geometry_checks", []):
        station = spec["alignment_id"], spec["station_id"]
        key = (*station, spec["kind"])
        if station not in stations or key in seen:
            raise ValueError(f"기하 검토 대상이 없거나 중복됩니다. {key}")
        seen.add(key)
        checks.append(_curve(spec, standards.get(spec.get("standard_id")), rules, project["mode"]))
    for kind, label in _LABEL.items():
        if not any(key[2] == kind for key in seen):
            checks.append(_record(label, "미검토", "검토할 선형 조건이 없습니다"))
    if not project.get("slope_ends"):
        checks.append(_record("사면 끝점", "미검토", "사면으로 지정한 끝점이 없습니다"))
    for spec in project.get("slope_ends", []):
        key = spec["alignment_id"], spec["station_id"], spec["face"]
        if key not in by_key:
            raise ValueError(f"사면 끝점의 단면이 없습니다. {key}")
        checks.append(_end(by_key[key], spec["side"]))
    return checks
