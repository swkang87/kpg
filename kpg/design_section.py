"""도로 한 단면의 수치만 변경한다. 공통 횡단과 다른 위치의 적용값은 유지한다."""
from copy import deepcopy

from designcore.geometry import number
from designcore.road import make_template


FIELDS = {
    "left_width_m": "좌측 반폭 (m)", "right_width_m": "우측 반폭 (m)",
    "left_slope_pct": "좌측 경사 (%)", "right_slope_pct": "우측 경사 (%)",
    "pavement_m": "포장 두께 (m)",
}
FACE = {"before": "직전", "after": "직후", "single": "일반"}
MODES = {"range": "구간기초", "station": "측점기초", "manual": "수동"}
SIDES = {"left": "좌측", "right": "우측"}


def mode(row, side):
    plan = row.get("planning", {}).get(side)
    if plan:
        return plan["mode"]
    return "station" if any(k.startswith(side+"_") for k in row.get("section_edit", {})) else "range"


def boundary_controls_width(project):
    boundary = project.get("pavement_boundary")
    return boundary is not None and boundary.get("purpose") != "existing_observed"


def _key(row):
    return row["station_m"], row["face"]


def standard(project, row):
    spec = project["templates"][row["template"]]
    values = {field: spec[field] if field == "pavement_m" else
              spec[field.split("_", 1)[0]][field.split("_", 1)[1]] for field in FIELDS}
    if "cross_detail" in project:
        from designcore.road_detail import read_detail
        left, right, *_ = read_detail(project["cross_detail"]).at(row["station_m"])
        values.update(left_slope_pct=left, right_slope_pct=right)
    return values


def index_edits(project):
    edits = project.get("section_edits", [])
    if not isinstance(edits, list):
        raise ValueError("section_edits에 단면별 변경 목록을 입력하세요")
    found = {}
    for entry in edits:
        if not isinstance(entry, dict) or entry.keys() - {"planning"} != {"station_m", "face", "template", "values"}:
            raise ValueError("개별 단면의 측점, 전후 구분, 표준횡단과 변경값을 확인하세요")
        face = entry["face"]
        s = float(number(entry["station_m"], "개별 횡단 측점"))
        if not isinstance(face, str) or face not in FACE or (s, face) in found:
            raise ValueError(f"{s} m 단면 변경의 전후 구분 또는 중복을 확인하세요")
        changes = entry["values"]
        plans = entry.get("planning", {})
        if not isinstance(plans, dict) or not plans.keys() <= SIDES.keys():
            raise ValueError("측점의 좌우 계획 구분을 확인하세요")
        for side, plan in plans.items():
            if (not isinstance(plan, dict) or plan.get("mode") not in ("manual", "station")
                    or plan.keys() - {"mode", "slope"}):
                raise ValueError("측점기초 또는 수동 계획 조건을 확인하세요")
            if "slope" in plan:
                from designcore.road_edges import build_edges
                build_edges({side: {"slope": plan["slope"]}})
        if not isinstance(changes, dict) or not (changes or plans) or not changes.keys() <= FIELDS.keys():
            raise ValueError("개별 단면에는 반폭, 횡단경사, 포장 두께만 지정할 수 있습니다")
        if boundary_controls_width(project) and any(k.endswith("width_m") for k in changes):
            raise ValueError("포장 경계 DXF가 지정된 도로의 반폭은 단면에서 바꿀 수 없습니다")
        found[s, face] = entry
    return found


def edited_spec(project, entry, template_name):
    if entry["template"] != template_name:
        raise ValueError("개별 편집한 측점의 표준횡단이 달라졌습니다. 개별 변경을 먼저 해제하세요")
    spec = deepcopy(project["templates"][template_name])
    for side, plan in entry.get("planning", {}).items():
        if "slope" in plan:
            spec.setdefault("edges", {}).setdefault(side, {})["slope"] = deepcopy(plan["slope"])
    for key, value in entry["values"].items():
        if key == "pavement_m":
            spec[key] = value
        else:
            side, field = key.split("_", 1)
            spec[side][field] = value
    return spec


def edited_template(project, entry, template_name):
    spec = edited_spec(project, entry, template_name)
    spec.pop("edges", None)
    return make_template(spec)


def with_edit(state, row, values, *, planning=None):
    """표준과 다른 값과 좌우의 명시적 측점 조건만 남긴다. 수동 쪽의 폭은 고정한다."""
    updated = deepcopy(state)
    project = updated.project
    base = standard(project, row)
    if not values.keys() <= FIELDS.keys():
        raise ValueError("지원하지 않는 단면 항목입니다")
    if planning is None:
        planning = row.get("planning", {})
    for side, title in SIDES.items():
        key = side + "_width_m"
        if planning.get(side, {}).get("mode") == "manual" and not boundary_controls_width(project):
            current = row.get("section_edit", {}).get(key, base[key])
            if values.get(key, current) != current:
                raise ValueError(f"{title} 수동 상태에서는 도로폭을 바꿀 수 없습니다. 측점기초를 선택하세요.")
            values = {**values, key: current}
    changes = {k: v for k, v in values.items() if number(v, FIELDS[k]) != number(base[k], FIELDS[k])}
    remaining = [e for e in project.get("section_edits", []) if _key(e) != _key(row)]
    if changes or planning:
        item = dict(station_m=row["station_m"], face=row["face"], template=row["template"], values=changes)
        if planning:
            item["planning"] = deepcopy(planning)
            for side in planning:
                for suffix in ("width_m", "slope_pct"):
                    key = side + "_" + suffix
                    if suffix != "width_m" or not boundary_controls_width(project):
                        changes[key] = values.get(key, base[key])
        edited_template(project, item, row["template"])
        remaining.append(item)
    if remaining:
        project["section_edits"] = remaining
    else:
        project.pop("section_edits", None)
    index_edits(project)
    return updated
